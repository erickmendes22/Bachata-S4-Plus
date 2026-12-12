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
         "    void PrepareSpiderSceneReadback();\n    void ProcessDownloadImages();")
    edit("texture_cache/texture_cache.h", "    bool DeferredImageReadbackEnabled() const;",
         """    struct SpiderSceneReadback {
        Vulkan::StagingBufferRef staging{};
        u64 image_uid{}, backing_uid{}, tick{}, mapping_generation{};
    } spider_scene_readback;
    void ReleaseSpiderSceneReadback();
    bool DeferredImageReadbackEnabled() const;""")
    edit(cache, "TextureCache::~TextureCache() {", "TextureCache::~TextureCache() {\n    ReleaseSpiderSceneReadback();")
    edit(cache, "void TextureCache::ProcessDownloadImages() {", STAGING + "\nvoid TextureCache::ProcessDownloadImages() {")
    edit(cache, """            const auto& image = slot_images[id];
            const auto& info = image.info;
            return image.SafeToDownload() && info.pixel_format == vk::Format::eR16Unorm &&
                   info.size == Extent3D{256, 128, 1} && info.pitch == 256 &&
                   info.resources == SubresourceExtent{} && info.num_samples == 1 &&
                   !info.props.is_tiled;""", """            return IsSpiderSceneReadbackImage(slot_images[id]);""")
    edit(cache, """        SynchronizeAliasDownload(image_id);
        if(!image.SafeToDownload()) continue;
        const bool exposure""", """        SynchronizeAliasDownload(image_id);
        if(!image.SafeToDownload()) continue;
        const auto& staged = spider_scene_readback;
        if (spider && staged.staging.buffer && IsSpiderSceneReadbackImage(image) &&
            staged.image_uid == image.image_uid && staged.backing_uid == image.backing->backing_uid &&
            runtime.SpiderReadbackUnchanged(staged.backing_uid)) {
            // The draw prefix already includes the copy. Publish its bytes before the guest fence.
            scheduler.Wait(staged.tick);
            staged.staging.Invalidate();
            if (Core::Memory::Instance()->TryWriteBackingAtGeneration(
                    image.info.guest_address, staged.staging.mapped, staged.staging.size,
                    staged.mapping_generation)) continue;
        }
        const bool exposure""")
    edit(cache, """    elden_exposure_downloads.clear();
    flush();""", """    elden_exposure_downloads.clear();
    ReleaseSpiderSceneReadback();
    flush();""")
    edit(cache, "        runtime.DownloadImage(&image,staging.buffer,std::span{&region,1});",
         "        runtime.DownloadImage(&image, staging.buffer, std::span{&region, 1}, spider);")


STAGING = r'''static bool IsSpiderSceneReadbackImage(const Image& image) {
    const auto& info = image.info;
    return image.backing && info.guest_address && image.SafeToDownload() && !info.props.is_tiled &&
           info.pixel_format == vk::Format::eR16Unorm && info.size == Extent3D{256, 128, 1} &&
           info.pitch == 256 && info.resources == SubresourceExtent{} && info.num_samples == 1;
}

void TextureCache::PrepareSpiderSceneReadback() {
    if (!readback_linear_images || !scheduler.CanStageSpiderScene()) return;
    static const bool enabled = [] {
        const auto* option = std::getenv("BB_SPIDERMAN_EARLY_LINEAR_COPY");
        const auto* fences = std::getenv("BB_SPIDERMAN_LINEAR_FENCE");
        const auto* async_fences = std::getenv("BB_ASYNC_FENCES");
        return (!option || option[0] != '0') && (!fences || fences[0] != '0') &&
               (!async_fences || async_fences[0] != '1');
    }();
    if (!enabled) return;

    std::scoped_lock image_lock{mutex};
    std::scoped_lock downloads{download_images_mutex};
    if (download_images.size() != 1 || spider_scene_readback.staging.buffer) return;
    const auto id = *download_images.begin();
    SynchronizeAliasDownload(id);
    auto& image = slot_images[id];
    if (!IsSpiderSceneReadbackImage(image)) return;
    constexpr u64 bytes = 256 * 128 * sizeof(u16);
    auto* memory = Core::Memory::Instance();
    const auto generation = memory->MappingGeneration();
    if (image.info.guest_size < bytes ||
        memory->ClampGpuRangeSize(image.info.guest_address, bytes) != bytes) return;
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
}

void TextureCache::ReleaseSpiderSceneReadback() {
    if (!spider_scene_readback.staging.buffer) return;
    runtime.WatchSpiderReadback(0);
    runtime.GetStagingPool().FreeDeferred(spider_scene_readback.staging);
    spider_scene_readback = {};
}
'''
