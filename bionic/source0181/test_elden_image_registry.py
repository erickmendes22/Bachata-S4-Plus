"""Exercise the Port's image lookup and epoch rules with the real production headers."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from test_pending_poll import function


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    root = parser.parse_args().source / "src"
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        includes = directory / "video_core/texture_cache"
        includes.mkdir(parents=True)
        (includes / "image.h").write_text(TYPES)
        (includes / "image_info.h").write_text('#include "image.h"\n')
        for header, signature in (("image_view.h", "constexpr bool EldenViewTypeCompatible("),
                                  ("volume_image.h", "inline bool SameVolumeTiling(")):
            body = function((root / "video_core/texture_cache" / header).read_text(), signature)
            if header == "image_view.h":
                source = (root / "video_core/texture_cache" / header).read_text()
                body = function(source, "constexpr AmdGpu::ImageType EldenViewType(") + "\n" + body
                cache = (root / "video_core/texture_cache/texture_cache.cpp").read_text()
                find = function(cache, "ImageId TextureCache::FindEldenImageLocked(")
                assert find.index("desc.view_info.type = EldenViewType(") < find.index("ImageIdentity::Hash(")
            (includes / header).write_text('#pragma once\n#include "image.h"\nnamespace VideoCore {\n' + body + "\n}\n")
        (includes / "host_compatibility.h").write_text(COMPATIBILITY)
        test = directory / "test.cpp"
        test.write_text(TEST)
        result = directory / "test"
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-fsanitize=undefined",
                        "-I", str(directory), "-I", str(root), str(test), "-o", str(result)], check=True)
        subprocess.run([str(result)], check=True)
    print("BACHATA_ELDEN_IMAGE_REGISTRY_PASS")


TYPES = r'''
#pragma once
#include <cstdint>
#include <vector>
#include "common/types.h"

namespace AmdGpu {
enum class ImageType : u64 { Color1D, Color1DArray, Color2D, Color2DArray, Color2DMsaa,
                             Color2DMsaaArray, Color3D, Cube };
}
namespace vk { enum class Format : u32 { Rgba, Other }; }
namespace VideoCore {
using ImageId = u32;
enum ImageFlagBits : u32 { Picked = 1, Registered = 2 };
constexpr bool True(u32 bits) { return bits != 0; }
constexpr bool False(u32 bits) { return bits == 0; }
struct Extent3D { u32 width, height, depth; bool operator==(const Extent3D&) const = default; };
struct Resources {
    u32 levels{1}, layers{1};
    bool Contains(const Resources& other) const { return levels >= other.levels && layers >= other.layers; }
};
struct ImageInfo {
    VAddr guest_address{};
    u32 guest_size{};
    Extent3D size{64, 64, 1};
    vk::Format pixel_format{};
    AmdGpu::ImageType type{AmdGpu::ImageType::Color2D};
    u32 num_samples{1}, pitch{}, tile_mode{}, array_mode{}, alt_tile{}, bank_swizzle{};
    struct { bool is_volume{}, is_block{}, is_tiled{}, is_depth{}, is_pow2{}; } props{};
    Resources resources{};
};
struct Image {
    ImageInfo info;
    u32 flags{Registered};
    bool Overlaps(VAddr address, u64 bytes) const {
        return info.guest_address < address + bytes && address < info.guest_address + info.guest_size;
    }
};
struct Slots {
    Image items[4];
    const Image& operator[](ImageId id) const { return items[id]; }
    Image& operator[](ImageId id) { return items[id]; }
    bool IsAllocated(ImageId id) const { return id && id < 4 && items[id].flags; }
};
}
'''

COMPATIBILITY = r'''
#pragma once
#include "image.h"
namespace VideoCore {
inline bool IsVulkanFormatCompatible(vk::Format a, vk::Format b) { return a == b; }
}
'''

TEST = r'''
#include <cassert>
#include <map>
#include "video_core/texture_cache/image_epochs.h"
#include "video_core/texture_cache/image_identity_cache.h"
#include "video_core/texture_cache/image_lookup.h"
using namespace VideoCore;
struct Pages {
    std::map<u64, std::vector<ImageId>> pages;
    const std::vector<ImageId>* find(u64 page) const {
        const auto it = pages.find(page);
        return it == pages.end() ? nullptr : &it->second;
    }
};
struct Description {
    enum Kind { Texture, RenderTarget } type{Texture};
    ImageInfo info;
    struct { AmdGpu::ImageType type{AmdGpu::ImageType::Color2D}; } view_info{};
};
int main() {
    const ImageInfo info{.guest_address = 0x1ff0, .guest_size = 0x40};
    Slots images{};
    images[1].info = info;
    images[2].info = info;
    images[3].info = info;
    images[2].flags |= Picked;
    Pages table{{{1, {1, 2}}, {2, {1, 2, 3}}}};
    std::vector<ImageId> overlaps;
    const auto view = AmdGpu::ImageType::Color2D;
    const auto lookup = [&] {
        overlaps.clear();
        return ImageLookup::Collect<12>(info, view, true, table, images, overlaps).exact;
    };
    assert(lookup() == 3 && (overlaps == std::vector<ImageId>{1, 3}));
    assert((images[2].flags & Picked) && !(images[1].flags & Picked) && !(images[3].flags & Picked));
    images[3].info.num_samples = 2;
    assert(lookup() == 1);
    const Description desc{.info = info};
    EldenWorkload::ImageEpochs epochs;
    const auto remember = [&] { return epochs.Get(info.guest_address, info.guest_size, 10); };
    epochs.Change(info.guest_address, info.guest_size, 1);
    const auto cache = ImageIdentity::Remember(desc, true, 1, remember(), -1, -1, true);
    assert(ImageIdentity::KeyMatches(cache, desc, true));
    assert(ImageIdentity::CanReuseExact(cache, desc, images, remember()));
    epochs.Change(0x800000, 4096, 2);
    assert(ImageIdentity::CanReuseExact(cache, desc, images, remember()));
    epochs.Change(0x2000, 16, 3);
    assert(!ImageIdentity::CanReuseExact(cache, desc, images, remember()));
    auto changed = desc;
    changed.view_info.type = AmdGpu::ImageType::Color3D;
    assert(!ImageIdentity::KeyMatches(cache, changed, true));
    assert(!ImageIdentity::CanReuseExact(
        ImageIdentity::Remember(desc, true, 1, remember(), 0, -1, true), desc, images, remember()));
    using enum AmdGpu::ImageType;
    Description cube{.info = info};
    cube.info.resources.layers = 6;
    cube.view_info.type = EldenViewType(Cube);
    assert(cube.view_info.type == Color2DArray && EldenViewType(Color3D) == Color3D);
    images[1].info = cube.info;
    overlaps.clear();
    assert(ImageLookup::Collect<12>(cube.info, cube.view_info.type, true, table, images, overlaps).exact == 1);
    const auto entry = ImageIdentity::Remember(cube, true, 1, remember(), -1, -1, true);
    for (int i = 0; i < 12873; ++i) {
        cube.view_info.type = EldenViewType(i % 2 ? Cube : Color2DArray);
        assert(ImageIdentity::KeyMatches(entry, cube, true));
        assert(ImageIdentity::CanReuseExact(entry, cube, images, remember()));
    }
    images[1].info.resources.layers = 5;
    assert(!ImageLookup::IsPerfectMatch(images[1].info, cube.info, cube.view_info.type, true));
    images[1].info = cube.info;
    images[1].info.pixel_format = vk::Format::Other;
    assert(!ImageLookup::IsPerfectMatch(images[1].info, cube.info, cube.view_info.type, true));
    images[1].flags = 0;
    assert(!ImageIdentity::CanReuseExact(cache, desc, images, cache.generation));
}
'''


if __name__ == "__main__":
    main()
