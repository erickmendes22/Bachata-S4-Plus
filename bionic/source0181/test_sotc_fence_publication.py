#!/usr/bin/env python3
"""Exercise the native EOP and EOS label callbacks in the shared core."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--source", required=True, type=Path)
args = parser.parse_args()
cp = (args.source / "src/video_core/amdgpu/liverpool.cpp").read_text()


def block(source, marker):
    start = source.index(marker)
    depth = 0
    for end in range(source.index("{", start), len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if depth == 0:
            return source[start:end + 1]
    raise AssertionError(marker)


def callback(event):
    case = cp[cp.index(f"case PM4ItOpcode::{event}: {{"):]
    return block(case, "[this](void* address, u64 data, u32 num_bytes)")


source = r"""
#include <bit>
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <string_view>
#include "common/bachata_title_ids.h"
using u64 = std::uint64_t;
using u32 = std::uint32_t;
using VAddr = std::uintptr_t;
#define ASSERT(x) assert(x)
unsigned epoch;
namespace Common {
struct ElfInfo {
    std::string_view serial;
    std::string_view GameSerial() const { return serial; }
    static ElfInfo& Instance() { static ElfInfo info; return info; }
};
}
namespace Core {
struct Memory {
    static Memory* Instance() { static Memory m; return &m; }
    bool TryWriteBacking(void* address, const void* data, u32 size) {
        ++epoch;
        std::memcpy(address, data, size);
        return true;
    }
};
}
struct Renderer {
    unsigned barrier_epoch{};
    void InvalidateMemory(VAddr address, u32 size, bool owned) {
        assert(size == 4 || size == 8);
        assert(owned && address);
        barrier_epoch = ++epoch;
    }
};
struct Liverpool {
    Renderer* rasterizer;
    std::atomic<u32> cp_fence_epoch{};
    std::atomic<bool> cp_parking{};
    std::mutex submit_mutex{};
    std::condition_variable submit_cv{};
    void WriteFenceValue(void*, u64, u32);
    void Eop(void* address, u64 value, u32 size) { auto cb = @EOP@; cb(address,value,size); }
    void Eos(void* address, u64 value, u32 size) { auto cb = @EOS@; cb(address,value,size); }
};
@HELPER@
int main() {
    for (auto serial : {"CUSA08809", "CUSA08034", "CUSA02299", "CUSA18723", "CUSA00093",
                        "CUSA00785", "CUSA00552", "OTHER"}) {
        Common::ElfInfo::Instance().serial = serial;
        const bool sotc = std::string_view(serial) == "CUSA08809" || std::string_view(serial) == "CUSA08034" ||
                          std::string_view(serial) == "CUSA02299" || std::string_view(serial) == "CUSA18723";
        Renderer renderer;
        Liverpool cp{&renderer};
        u64 label = 0;
        epoch = 0;
        cp.Eop(&label, 0x123456789abcdefULL, 8);
        assert(label == 0x123456789abcdefULL && epoch == (sotc ? 2u : 1u));
        assert(renderer.barrier_epoch == (sotc ? 1u : 0u));
        auto expected = (label & 0xffffffff00000000ULL) | 57;
        cp.Eos(&label, 57, 4);
        assert(label == expected && epoch == (sotc ? 4u : 2u));
        assert(renderer.barrier_epoch == (sotc ? 3u : 0u));
        cp.rasterizer = nullptr;
        cp.Eop(&label, 77, 8);
        assert(label == 77 && epoch == (sotc ? 5u : 3u));
        assert(cp.cp_fence_epoch == (std::string_view(serial)=="CUSA02299" ? 3u : 0u));
    }
}
"""
source = source.replace("@EOP@", callback("EventWriteEop")).replace("@EOS@", callback("EventWriteEos"))
source = source.replace("@HELPER@", block(cp, "void Liverpool::WriteFenceValue("))
with TemporaryDirectory() as directory:
    src = Path(directory) / "fence.cpp"
    binary = Path(directory) / "fence"
    src.write_text(source)
    subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror", "-I", str(args.source / "src"), str(src), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print("SotC and retail EOP/EOS publication ordering and title isolation passed")
