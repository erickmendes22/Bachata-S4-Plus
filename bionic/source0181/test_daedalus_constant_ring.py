"""Exercise the generated ring with simulated Vulkan timeline completion."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile

from test_pending_poll import function


parser = argparse.ArgumentParser()
parser.add_argument("--source", type=Path, required=True)
video = parser.parse_args().source / "src/video_core"
vk = video / "renderer_vulkan"
ring = (vk / "vk_constant_ring.h").read_text()
rasterizer = (vk / "vk_rasterizer.cpp").read_text()
liverpool = (video / "amdgpu/liverpool.cpp").read_text()
flip = liverpool.split("case PM4CmdNop::PayloadType::PatchedFlip: {", 1)[1].split("break;", 1)[0]
assert "BachataCompat::IsEldenRing(serial) || BachataCompat::IsSpiderMan(serial)" in flip
assert flip.index("DrainDrawQueue()") < flip.index("rasterizer->OnGuestFlip()")
assert flip.index("rasterizer->OnGuestFlip()") < flip.index("Platform::InterruptId::GfxFlip")
assert "daedalus_constants->NextEpochIfFull()" in rasterizer
assert "daedalus_constants->Stamp()" in rasterizer
assert "(BachataCompat::EldenRing() || BachataCompat::SpiderMan()) &&" in rasterizer
assert "liverpool->OnDrawThread();" in rasterizer
assert "stream_elden_scene && !desc.is_written && !desc.is_formatted && size == original_size" in rasterizer
assert "!attachment_feedback_loop && !metadata_clear_consumed" in function(rasterizer, "void Rasterizer::Draw(")
assert rasterizer.index("texture_cache.ResolveImageReadbacks(address, size, true);",
                        rasterizer.index("bool Rasterizer::BindDaedalusConstants(")) < rasterizer.index(
                            "ring.Copy(address, std::span(snapshot).first(size), alignment)")

cpp = r'''
#include <cassert>
#include <cstdint>
#include <vector>
using u8 = uint8_t;
using u64 = uint64_t;
using VAddr = u64;
#define ASSERT(condition) assert(condition)
u64 XXH3_64bits(const void*, std::size_t) { return 0; } // force collisions
namespace Vulkan {
struct Instance {
    u64 NonCoherentAtomSize() const { return 256; }
};
struct Scheduler {
    u64 tick = 1;
    struct Semaphore {
        u64 completed{};
        void Refresh() {}
        bool IsFree(u64 tick) const { return tick <= completed; }
    } semaphore;
    u64 CurrentTick() const { return tick; }
    Semaphore* GetWorkSemaphore() { return &semaphore; }
    void NoteSpiderFlip() {}
};
}
namespace VideoCore {
enum class MemoryType { HostCached, Stream };
struct Buffer {
    std::vector<u8> mapped_data;
    Buffer(const Vulkan::Instance&, u64, u64 size, MemoryType, const char*) : mapped_data(size) {}
    void Flush(u64 offset, u64 size) { assert(offset % 256 == 0 && size != 0); }
};
}
/* RING */
using u32 = uint32_t;
namespace Shader {
namespace Backend { struct Bindings { u32 buffer{}; }; }
struct PushData { void AddOffset(u32, u64 offset) { assert(offset == 0); } };
}
namespace Vulkan {
struct Stream {
    u32 commits{};
    bool full{};
    std::array<u8, 64 * 1024> bytes{};
    auto Handle() const { return 1; }
    std::pair<u8*, u64> Map(u64 size, u64 alignment, bool wait) {
        assert(size <= bytes.size() && alignment == 256 && !wait);
        return {full ? nullptr : bytes.data(), 256};
    }
    void Commit() { ++commits; }
};
struct Buffers {
    Stream stream;
    bool dirty{true}, gpu{};
    bool IsRegionCpuModified(VAddr, u64) const { return dirty; }
    bool IsRegionGpuModified(VAddr, u64) const { return gpu; }
    Stream& GetStreamBuffer() { return stream; }
};
struct Textures { void ResolveImageReadbacks(VAddr, u64, bool owner) { assert(owner); } };
struct Memory {
    u64 generation{};
    bool remap{};
    u64 MappingGeneration() const { return generation; }
    bool TryReadBacking(VAddr, u8* data, u64 size) {
        std::memset(data, 71, size);
        if (remap) generation += 2;
        return true;
    }
};
struct Rasterizer {
    struct Binding { int buffer; u64 offset, size; };
    struct Device : Instance { u64 UniformMinAlignment() const { return 64; } } instance;
    Scheduler scheduler;
    u64 elden_scene_bytes{};
    Buffers buffer_cache;
    Textures texture_cache;
    Memory backing;
    Memory* memory{&backing};
    std::vector<Binding> buffer_infos;
    bool BindEldenSceneData(VAddr, u64, u64, Shader::Backend::Bindings&, Shader::PushData&);
    void OnGuestFlip();
};
/* BIND_LARGE */
/* GUEST_FLIP */
}
int main() {
    Vulkan::Instance instance;
    Vulkan::Scheduler scheduler;
    Vulkan::ConstantRing ring(instance, scheduler);
    using Ring = Vulkan::ConstantRing;
    std::vector<u8> bytes(Ring::EpochBytes, 19);
    constexpr VAddr address = 0x40000;
    const auto first = ring.Copy(address, bytes, 16);
    assert(first && *first == 0);
    ring.Stamp();
    // A new submission rebinds the same bytes without allocating anything.
    scheduler.tick = 2;
    assert(ring.Copy(address, bytes, 16) == first);
    ring.Stamp();
    ring.NextEpochIfFull();
    scheduler.tick = 3;
    const auto second = ring.Copy(address, bytes, 16);
    assert(second && *second == Ring::EpochBytes);
    ring.Stamp();
    ring.NextEpochIfFull();
    // Different contents with the same hash must never produce a stale descriptor.
    auto changed = bytes;
    changed.back() = 37;
    const auto small = ring.Copy(address, std::span(bytes).first(17), 16);
    assert(small && *small == 2 * Ring::EpochBytes);
    auto different = std::span(changed).first(17);
    different.back() = 42;
    const auto collision = ring.Copy(address, different, 16);
    assert(collision && *collision == *small + 256);
    assert(ring.Buffer().mapped_data[*small + 16] == 19);
    assert(ring.Buffer().mapped_data[*collision + 16] == 42);
    assert(ring.Copy(0, bytes, 16));
    ring.Stamp();
    ring.NextEpochIfFull();
    scheduler.tick = 4;
    scheduler.semaphore.completed = 1;
    assert(!ring.Copy(0, changed, 16)); // would overwrite the rebind from tick 2
    assert(ring.Buffer().mapped_data[*first] == 19);
    scheduler.semaphore.completed = 2;
    const auto wrapped = ring.Copy(0, changed, 16);
    assert(wrapped && *wrapped == 0 && ring.Buffer().mapped_data[16] == 42);
    assert(ring.Buffer().mapped_data[*second] == 19);
    assert(!ring.Copy(0, {}, 16));
    unsetenv("BB_ELDEN_STREAM_BUDGET_KB");
    Vulkan::Rasterizer rasterizer;
    Shader::Backend::Bindings bindings;
    Shader::PushData offsets;
    constexpr u64 span = 64 * 1024;
    const auto bind = [&](u64 size = 64 * 1024) {
        return rasterizer.BindEldenSceneData(address, size, 16, bindings, offsets);
    };
    assert(!bind(span + 1));
    rasterizer.buffer_cache.dirty = false;
    assert(!bind());
    rasterizer.buffer_cache.dirty = true;
    rasterizer.buffer_cache.gpu = true;
    assert(!bind());
    rasterizer.buffer_cache.gpu = false;
    rasterizer.backing.remap = true;
    assert(!bind() && rasterizer.buffer_cache.stream.commits == 0);
    rasterizer.backing.remap = false;
    rasterizer.buffer_cache.stream.full = true;
    assert(!bind());
    rasterizer.buffer_cache.stream.full = false;
    for (int i = 0; i < 16; ++i) assert(bind());
    assert(!bind());
    rasterizer.OnGuestFlip();
    assert(bind() && rasterizer.buffer_cache.stream.commits == 17);
    assert(rasterizer.buffer_infos.back().offset == 256 && rasterizer.buffer_infos.back().size == span);
    assert(rasterizer.buffer_cache.stream.bytes.back() == 71);
}
'''
ring = re.sub(r"^#include (?:\"[^\"]+\"|<xxhash\.h>)\n|^#pragma once\n", "", ring, flags=re.M)
with tempfile.TemporaryDirectory() as directory:
    source = Path(directory) / "ring.cpp"
    binary = source.with_suffix("")
    source.write_text(cpp.replace("/* RING */", ring).replace(
        "/* BIND_LARGE */", function(rasterizer, "bool Rasterizer::BindEldenSceneData(")).replace(
        "/* GUEST_FLIP */", function(rasterizer, "void Rasterizer::OnGuestFlip(")))
    subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
                    "-fsanitize=undefined", str(source), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print("BACHATA_DAEDALUS_CONSTANT_RING_PASS")
