"""Bring the Ports' image identity, registry spans and alias selection to the shared cache."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    cache = root / "src/video_core/texture_cache"
    donor = Path(__file__).with_name("retail_renderer")
    for name in ("image_identity_cache.h", "image_lookup.h", "image_epochs.h"):
        shutil.copyfile(donor / name, cache / name)

    def edit(name: str, old: str, new: str, count: int = 1) -> None:
        path = cache / name
        text = path.read_text()
        if text.count(old) != count:
            raise ValueError(f"Elden image registry anchor changed in {name}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    edit("image_view.h", "struct ImageViewInfo {", (donor / "elden_view_type.inc").read_text() + "\nstruct ImageViewInfo {")
    edit("image_view.cpp", '#include "common/logging/log.h"',
         '#include "common/logging/log.h"\n#include "common/bachata_compat_profile.h"')
    edit("image_view.cpp", "    type = image.GetViewType(desc.is_array);",
         """    type = image.GetViewType(desc.is_array);
    if (type == AmdGpu::ImageType::Cube && BachataCompat::EldenRing()) {
        type = EldenViewType(type);
    }""")
    edit("image_view.cpp", "    if (!IsViewTypeCompatible(info.type, image.info.type)) {",
         """    const bool compatible = BachataCompat::EldenRing()
        ? EldenViewTypeCompatible(info.type, image.info.type)
        : IsViewTypeCompatible(info.type, image.info.type);
    if (!compatible) {""")
    edit("texture_cache.h", '#include "video_core/texture_cache/image_view.h"',
         '#include "video_core/texture_cache/image_view.h"\n'
         '#include "video_core/texture_cache/image_epochs.h"\n'
         '#include "video_core/texture_cache/image_identity_cache.h"')
    edit("texture_cache.h", "    std::atomic<u64> registry_generation{0};", """    std::atomic<u64> registry_generation{0};
    struct EldenRegistry {
        std::array<ImageIdentity::Entry<BindingType>, 4096> entries{};
        EldenWorkload::ImageEpochs epochs;
    };
    std::unique_ptr<EldenRegistry> elden_registry;
    std::unique_ptr<EldenWorkload::ImageEpochs> spider_set_epochs;
    ImageId FindEldenImageLocked(ImageDesc& desc, bool exact_fmt);""")
    edit("texture_cache.cpp", '#include "video_core/texture_cache/texture_cache.h"',
         '#include "video_core/texture_cache/texture_cache.h"\n'
         '#include "video_core/texture_cache/image_lookup.h"')
    edit("texture_cache.cpp", "    const bool memo_on = BachataCompat::Order1886();",
         """    if (elden_registry) return FindEldenImageLocked(desc, exact_fmt);
    const bool memo_on = BachataCompat::Order1886();""")
    edit("texture_cache.cpp", "ImageId TextureCache::FindImage(ImageDesc& desc, bool exact_fmt) {",
         (donor / "find_elden_image.inc").read_text() +
         "\nImageId TextureCache::FindImage(ImageDesc& desc, bool exact_fmt) {")
    for flag in ("    image.flags |= ImageFlagBits::Registered;",
                 "    image.flags &= ~ImageFlagBits::Registered;"):
        edit("texture_cache.cpp", flag + "\n    registry_generation.fetch_add(1, std::memory_order_release);",
             flag + """
    const u64 epoch = registry_generation.fetch_add(1, std::memory_order_release) + 1;
    if (elden_registry) elden_registry->epochs.Change(image.info.guest_address, image.info.guest_size, epoch);
    if (spider_set_epochs) spider_set_epochs->Change(image.info.guest_address, image.info.guest_size, epoch);""")
    edit("texture_cache.cpp", "                             BachataCompat::SpiderMan()} {",
         """                             BachataCompat::SpiderMan()} {
    if (BachataCompat::EldenRing()) elden_registry = std::make_unique<EldenRegistry>();
    if (BachataCompat::SpiderMan()) {
        const auto* setting = std::getenv("BB_SPIDERMAN_TEXTURE_SET_RANGES");
        if (!setting || setting[0] != '0') {
            spider_set_epochs = std::make_unique<EldenWorkload::ImageEpochs>();
        }
    }""")
