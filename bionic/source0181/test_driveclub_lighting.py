"""Exercise the DRIVECLUB cull/resolve and HTILE bindings from effective C++."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    src = cli.parse_args().source / "src"
    raster = (src / "video_core/renderer_vulkan/vk_rasterizer.cpp").read_text()
    header = (src / "video_core/renderer_vulkan/vk_rasterizer.h").read_text()
    begin = header.index("    struct DriveclubLightingBinding {")
    end = header.index("    struct DriveclubCubeConstants", begin)
    declarations = header[begin:end]
    lighting = raster[raster.index("namespace {\nconstexpr u64 DriveclubCubePrefilter"):
                      raster.index("void Rasterizer::SnapshotDriveclubCube(")]
    bindings = function(raster, "void Rasterizer::BindBuffers(")
    assert "bound_buffers.emplace_back(list.buffer, 0, list.size, desc.is_written)" in bindings
    assert "data + stage.driveclub_tile_count_reg * sizeof(u32)" in bindings
    assert "RetireDriveclubLightingList(addr, size)" in function(raster, "void Rasterizer::UnmapMemory(")

    code = r"""
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <functional>
#include <memory>
#include <unordered_map>
#include <utility>
#include <vector>

using u64 = std::uint64_t;
using VAddr = u64;
using u32 = std::uint32_t;
namespace BachataCompat {
bool active = true;
bool Driveclub() { return active; }
}
namespace Common {
u64 AlignUp(u64 value, u64 align) { return (value + align - 1) & ~(align - 1); }
}
struct Instance {
    u64 max_range = 1 << 26;
    u64 StorageMaxRange() const { return max_range; }
};
struct Memory {
    bool valid = true;
    std::array<u32, 2> extent{1920, 1080};
    u64 ClampRangeSize(VAddr, u64 size) const { return valid ? size : 0; }
    bool TryReadBacking(VAddr addr, void* out, u64 size) {
        if (!valid || addr != 0x20000 + 22 * sizeof(u32) || size != sizeof(extent)) return false;
        std::memcpy(out, extent.data(), size);
        return true;
    }
};
struct BufferCache {
    bool gpu_owned = false;
    bool IsRegionGpuModified(VAddr, u64) const { return gpu_owned; }
};
namespace VideoCore {
enum class MemoryType { DeviceLocal };
struct Buffer {
    u64 size;
    Buffer(const Instance&, u64, u64 bytes, MemoryType, const char*) : size{bytes} {}
    u64 SizeBytes() const { return size; }
};
}
struct Scheduler {
    std::vector<std::move_only_function<void()>> retired;
    void DeferOperation(auto f) { retired.emplace_back(std::move(f)); }
};
struct Runtime {
    u32 fills{};
    u64 fill_size{};
    u32 fill_value{};
    void FillBuffer(const VideoCore::Buffer* b, u64 offset, u64 size, u32 value) {
        assert(offset == 0 && size <= b->SizeBytes());
        ++fills;
        fill_size = size;
        fill_value = value;
    }
};
namespace Shader {
enum class SwStage { Compute, Fragment };
struct Desc {
    VAddr base_address{};
    u64 size{};
    bool is_written{};
    bool IsSpecial() const { return false; }
    u64 GetSize() const { return size; }
};
struct Info {
    u64 pgm_hash{};
    SwStage sw_stage{};
    std::vector<Desc> buffers;
    u32 driveclub_tile_count_reg{4};
    std::array<u32, 16> flattened_ud_buf{};
    struct Sharps {
        Desc GetBuffer(const Info&, const Desc& descriptor) const { return descriptor; }
    } order_sharps;
};
}
struct Rasterizer {
    Instance instance;
    Memory guest;
    Memory* memory{&guest};
    BufferCache buffer_cache;
    Scheduler scheduler;
    Runtime runtime;
@DECLARATIONS@
};
@IMPLEMENTATION@

int main() {
    Rasterizer r{};
    Shader::Info writer{}, reader{};
    writer.pgm_hash = DriveclubLightCulling;
    writer.sw_stage = Shader::SwStage::Compute;
    writer.buffers.resize(6);
    writer.buffers[0] = {0x20000, 112, false};
    writer.buffers[5] = {0x40000, 4096, true};
    reader.pgm_hash = DriveclubLightResolve;
    reader.sw_stage = Shader::SwStage::Fragment;
    reader.buffers.resize(2);
    reader.buffers[1] = {0x40000, 4096, false};

    assert(!r.GetDriveclubLightingList(reader).buffer);
    BachataCompat::active = false;
    assert(!r.GetDriveclubLightingList(writer).buffer);
    BachataCompat::active = true;
    r.guest.valid = false;
    assert(!r.GetDriveclubLightingList(writer).buffer);
    r.guest.valid = true;
    r.buffer_cache.gpu_owned = true;
    assert(!r.GetDriveclubLightingList(writer).buffer);
    r.buffer_cache.gpu_owned = false;
    r.instance.max_range = 0x20000;
    assert(!r.GetDriveclubLightingList(writer).buffer);
    r.instance.max_range = 1 << 26;

    const auto a = r.GetDriveclubLightingList(writer);
    assert(a.tiles == 120 * 68 && a.size == u64(a.tiles) * 100 && a.slot == 5);
    const auto b = r.GetDriveclubLightingList(reader);
    assert(b.buffer == a.buffer && b.size == a.size && b.slot == 1);
    r.RetireDriveclubLightingList(0x10000, 0x1000);
    assert(r.GetDriveclubLightingList(reader).buffer == a.buffer);

    r.guest.extent = {3840, 2160};
    const auto c = r.GetDriveclubLightingList(writer);
    assert(c.size == 240 * 135 * 100 && c.buffer != a.buffer);
    assert(r.scheduler.retired.size() == 1);
    r.RetireDriveclubLightingList(0x40010, 16);
    assert(!r.GetDriveclubLightingList(reader).buffer && r.scheduler.retired.size() == 2);
    assert(r.GetDriveclubLightingList(writer).buffer);
    r.guest.extent = {16, 16};
    assert(!r.GetDriveclubLightingList(writer).buffer && !r.GetDriveclubLightingList(reader).buffer);

    const auto* htile = r.GetDriveclubLightingHtile(257);
    assert(r.runtime.fills == 1 && r.runtime.fill_size == 260);
    assert(r.runtime.fill_value == 0x0003f00f);
    assert(r.GetDriveclubLightingHtile(64) == htile && r.runtime.fills == 1);
    assert(r.GetDriveclubLightingHtile(512) != htile && r.runtime.fills == 2);
}
"""
    code = code.replace("@DECLARATIONS@", declarations).replace("@IMPLEMENTATION@", lighting)
    with tempfile.TemporaryDirectory() as directory:
        test = Path(directory) / "driveclub_lighting"
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror",
                        "-x", "c++", "-", "-o", str(test)], input=code, text=True, check=True)
        subprocess.run([str(test)], check=True)
    print("BACHATA_DRIVECLUB_LIGHTING_PASS")


if __name__ == "__main__":
    main()
