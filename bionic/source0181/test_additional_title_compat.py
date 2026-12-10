"""Run the integrated memory, allocator and Vulkan contracts with host fixtures."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    src = (args.source / "src").resolve()
    kernel = (src / "core/libraries/kernel/kernel.cpp").read_text()
    space = (src / "core/address_space.cpp").read_text()
    memory = (src / "core/memory.cpp").read_text()
    renderer = src / "video_core/renderer_vulkan"
    device = (renderer / "vk_instance.h").read_text()
    assert 'LIB_FUNCTION("py6L8jiVAN8", "libkernel", 1, "libkernel",' in kernel
    assert 'instance.IsSubgroupSize64Supported(stage.stage)' in (
        renderer / "vk_graphics_pipeline.cpp").read_text()
    assert 'instance.IsSubgroupSize64Supported(vk::ShaderStageFlagBits::eCompute)' in (
        renderer / "vk_compute_pipeline.cpp").read_text()

    program = r'''
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <map>
#include <string_view>
#include "common/bachata_title_ids.h"

using u32 = std::uint32_t;
using u64 = std::uint64_t;
using VAddr = u64;
#define PS4_SYSV_ABI
#define ASSERT_MSG(condition, ...) assert(condition)
#define LOG_INFO(...) ((void)0)
#define LOG_ERROR(...) ((void)0)
#define MAP_FAILED (reinterpret_cast<void*>(-1))
constexpr int MAP_FIXED = 16;
constexpr int protection_flags = 3;
constexpr u64 USER_MAX = 0x3FFFFFFFFFULL;
constexpr u64 user_base = 0x1000000000ULL;
constexpr u64 GiB = 1ULL << 30;
unsigned mappings{}, unmaps{}, allocations{};
enum class Reserve { Exact, Different, Failed };
Reserve behavior;
void* mmap(void* hint, u64 size, int, int flags, int, u64) {
    ++mappings;
    assert(!flags && hint == reinterpret_cast<void*>(256 * GiB) && size == 80 * GiB);
    if (behavior == Reserve::Exact) return hint;
    if (behavior == Reserve::Failed) return MAP_FAILED;
    return reinterpret_cast<void*>(64 * GiB);
}
void munmap(void* pointer, u64 size) {
    ++unmaps;
    assert(pointer == reinterpret_cast<void*>(64 * GiB) && size == 80 * GiB);
}
namespace Common {
struct ElfInfo {
    static ElfInfo& Instance() { static ElfInfo instance; return instance; }
    std::string_view GameSerial() const { return serial; }
    std::string_view serial;
};
template<class T, class U>
constexpr T AlignUp(T value, U alignment) { return (value + alignment - 1) & ~(T(alignment) - 1); }
}
u64 reserve(std::string_view serial) {
    Common::ElfInfo::Instance().serial = serial;
    u64 user_size = USER_MAX + 1 - user_base;
    constexpr int map_flags = MAP_FIXED;
    @RESERVATION@
    return user_size;
}
struct MemoryManager {
    struct Range {
        VAddr base;
        u64 size;
        bool IsFree() const { return true; }
        bool Contains(VAddr address, u64 bytes) const { return address + bytes <= base + size; }
    };
    struct AddressSpace {
        u64 size;
        VAddr SystemManagedVirtualBase() const { return user_base; }
        VAddr UserVirtualBase() const { return user_base; }
        u64 UserVirtualSize() const { return size; }
    } impl;
    std::map<VAddr, Range> vma_map;
    explicit MemoryManager(u64 size) : impl{size}, vma_map{{user_base, {user_base, size}}} {}
    auto FindVMA(VAddr address) { return std::prev(vma_map.upper_bound(address)); }
    VAddr SearchFree(VAddr virtual_addr, u64 size, u32 alignment);
};
@SEARCH@
namespace Libraries::LibcInternal {
void* FexLibcGuestAllocate(std::size_t size) {
    ++allocations;
    static std::array<u64, 14> table;
    assert(size == sizeof(table));
    table.fill(0xaa);
    return &table;
}
}
@ALLOCATOR@
namespace vk {
enum class ShaderStageFlagBits : unsigned { eVertex = 1, eHull = 2, eDomain = 4, eCompute = 8 };
constexpr unsigned operator&(unsigned flags, ShaderStageFlagBits stage) {
    return flags & static_cast<unsigned>(stage);
}
}
struct Instance {
    struct { bool subgroupSizeControl = true; } vk13_features;
    struct { unsigned minSubgroupSize = 32, maxSubgroupSize = 64, requiredSubgroupSizeStages = 9; }
        vk13_props;
    @SUBGROUP@
};
int main() {
    constexpr auto hint = 0x5000000000ULL;
    constexpr auto bytes = 0xe5a00000ULL;
    constexpr auto alignment = 0x200000;
    MemoryManager ordinary{reserve("CUSA00785")};
    assert(!mappings && ordinary.SearchFree(hint, bytes, alignment) == VAddr(-1));
    for (auto serial : {"CUSA00003", "CUSA00093"}) {
        behavior = Reserve::Exact;
        MemoryManager driveclub{reserve(serial)};
        assert(driveclub.SearchFree(hint, bytes, alignment) == hint);
        assert(driveclub.SearchFree(hint, 32 * GiB, alignment) == VAddr(-1));
    }
    behavior = Reserve::Different;
    MemoryManager unsupported{reserve("CUSA00093")};
    assert(mappings == 3 && unmaps == 1);
    assert(unsupported.SearchFree(hint, bytes, alignment) == VAddr(-1));
    behavior = Reserve::Failed;
    assert(reserve("CUSA00093") == ordinary.impl.size && mappings == 4 && unmaps == 1);

    auto* table = static_cast<const std::array<u64, 14>*>(sceKernelGetSanitizerMallocReplaceExternal());
    assert(table && table->front() == 0x70 && (*table)[2] == 0);
    assert(std::all_of(table->begin() + 1, table->end(), [](u64 hook) { return !hook; }));
    assert(table == sceKernelGetSanitizerMallocReplaceExternal() && allocations == 1);

    using Stage = vk::ShaderStageFlagBits;
    Instance instance;
    assert(instance.IsSubgroupSize64Supported(Stage::eVertex));
    assert(instance.IsSubgroupSize64Supported(Stage::eCompute));
    assert(!instance.IsSubgroupSize64Supported(Stage::eHull));
    assert(!instance.IsSubgroupSize64Supported(Stage::eDomain));
    instance.vk13_props.requiredSubgroupSizeStages |= 6;
    assert(instance.IsSubgroupSize64Supported(Stage::eHull));
    assert(instance.IsSubgroupSize64Supported(Stage::eDomain));
    instance.vk13_features.subgroupSizeControl = false;
    assert(!instance.IsSubgroupSize64Supported(Stage::eCompute));
    instance.vk13_features.subgroupSizeControl = true;
    instance.vk13_props.maxSubgroupSize = 32;
    assert(!instance.IsSubgroupSize64Supported(Stage::eCompute));
    instance.vk13_props.minSubgroupSize = instance.vk13_props.maxSubgroupSize = 128;
    assert(!instance.IsSubgroupSize64Supported(Stage::eCompute));
}
'''
    for name, fragment in {
        "RESERVATION": function(space, "if (BachataCompat::IsDriveclub("),
        "SEARCH": function(memory, "VAddr MemoryManager::SearchFree("),
        "ALLOCATOR": function(kernel, "void* PS4_SYSV_ABI sceKernelGetSanitizerMallocReplaceExternal()"),
        "SUBGROUP": function(device, "bool IsSubgroupSize64Supported(vk::ShaderStageFlagBits stage)"),
    }.items():
        program = program.replace(f"@{name}@", fragment)
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory)
        unit = out / "ports.cpp"
        exe = out / "ports"
        unit.write_text(program)
        subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
                        "-DSHADPS4_ENABLE_FEX_GUEST_CPU", "-I", str(src), str(unit), "-o", str(exe)],
                       check=True)
        subprocess.run([str(exe)], check=True)
    print("BACHATA_THREE_PORT_CONTRACTS_PASS: Driveclub high hint, retail guest allocator table, Vulkan subgroup stage mask")


if __name__ == "__main__":
    main()
