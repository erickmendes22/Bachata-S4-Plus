"""Publish the Elden Ring exposure texel through Bachata's batched readback."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src/video_core"

    def edit(file: str, old: str, new: str, count: int = 1) -> None:
        path = src / file
        data = path.read_text()
        if data.count(old) != count:
            raise ValueError(f"Elden exposure anchor changed in {file}: {old[:90]!r}")
        path.write_text(data.replace(old, new))

    header = "texture_cache/texture_cache.h"
    texture = "texture_cache/texture_cache.cpp"
    raster = "renderer_vulkan/vk_rasterizer.cpp"
    edit(header, "    void ProcessDownloadImages();",
         "    void ProcessDownloadImages();\n    void QueueEldenExposure(ImageId id);")
    edit(header, "    std::unordered_set<ImageId> download_images;",
         """    std::unordered_set<ImageId> download_images;
    std::unordered_set<ImageId> elden_exposure_downloads;""")
    edit(texture, "void TextureCache::ProcessDownloadImages() {",
         """void TextureCache::QueueEldenExposure(ImageId id) {
    const auto& info = slot_images[id].info;
    if (!info.guest_address || info.pixel_format != vk::Format::eR32G32Sfloat ||
        info.size != Extent3D{1, 1, 1} || info.resources != SubresourceExtent{} ||
        info.num_samples != 1 || info.guest_size < 2 * sizeof(float)) return;
    std::scoped_lock lock{download_images_mutex};
    elden_exposure_downloads.insert(id);
    download_images.insert(id);
}

void TextureCache::ProcessDownloadImages() {""")
    edit(texture, """        const u64 bytes=u64{image.info.pitch}*image.info.size.height*image.info.size.depth*
            image.info.resources.layers*(image.info.num_bits/8);""",
         """        const bool exposure = elden_exposure_downloads.contains(image_id);
        const u64 bytes = exposure ? 2 * sizeof(float) :
            u64{image.info.pitch} * image.info.size.height * image.info.size.depth *
            image.info.resources.layers * (image.info.num_bits / 8);""")
    edit(texture, """            .bufferRowLength=image.info.pitch,
            .bufferImageHeight=image.info.size.height,""",
         """            .bufferRowLength=exposure ? 0 : image.info.pitch,
            .bufferImageHeight=exposure ? 0 : image.info.size.height,""")
    edit(texture, """    download_images.clear();
    flush();
}""", """    download_images.clear();
    elden_exposure_downloads.clear();
    flush();
}""")
    # Shape-change and deletion paths both retire pending bookkeeping for the old slot.
    edit(texture, """        download_images.erase(image_id);
    }
    const auto& old_meta""",
         """        download_images.erase(image_id);
        elden_exposure_downloads.erase(image_id);
    }
    const auto& old_meta""")
    edit(texture, """        if (download_images.contains(image_id)) {
            download_images.erase(image_id);
        }""",
         """        download_images.erase(image_id);
        elden_exposure_downloads.erase(image_id);""")
    edit(raster, """            const auto binding = image.binding;

            // The image is either bound as storage""",
         """            const auto binding = image.binding;
            if (is_storage && stage.sw_stage == Shader::SwStage::Compute &&
                stage.pgm_hash == 0x23a45031 && BachataCompat::EldenRing()) {
                const auto& cs = liverpool->GetCsRegs();
                if (EldenEffects::IsExposureReadbackDispatch(stage.pgm_hash, cs.dim_x, cs.dim_y,
                                                            cs.dim_z)) {
                    texture_cache.QueueEldenExposure(image_id);
                }
            }

            // The image is either bound as storage""")
