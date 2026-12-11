"""Apply additional title contracts to the single Android/FEX source tree."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(file: str, before: str, after: str) -> None:
        path = src / file
        content = path.read_text()
        if content.count(before) != 1:
            raise ValueError(f"Title compatibility source changed in {file}: {before[:90]!r}")
        path.write_text(content.replace(before, after))

    titles = "common/bachata_title_ids.h"
    edit(titles, "constexpr bool IsIss", """constexpr bool IsDriveclub(std::string_view serial) {
    return serial == "CUSA00003" || serial == "CUSA00064" || serial == "CUSA00066" ||
           serial == "CUSA00093" || serial == "CUSA00879";
}
constexpr bool IsIss""")
    space = "core/address_space.cpp"
    edit(space, '#include "common/elf_info.h"',
         '#include "common/elf_info.h"\n#include "common/bachata_title_ids.h"')
    edit(space, """        const VAddr region_end = USER_MAX + 1;
        const auto virtual_size = region_end - region_begin;""", """        const VAddr region_end = USER_MAX + 1;""")
    edit(space, """        auto* virtual_base = reinterpret_cast<u8*>(SYSTEM_MANAGED_MIN);
        system_managed_base = virtual_base;""", """        if (BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial())) {
            // The Port honors the direct-memory hint at 0x5000000000. Reserve
            // only its required high window on Android, without replacing a
            // native mapping or committing RAM for the address reservation.
            constexpr VAddr driveclub_begin = USER_MAX + 1;
            constexpr VAddr driveclub_end = 0x5400000000ULL;
            constexpr auto driveclub_size = driveclub_end - driveclub_begin;
            void* const hint = reinterpret_cast<void*>(driveclub_begin);
            void* const reserved = mmap(hint, driveclub_size, protection_flags,
                                        map_flags & ~MAP_FIXED, -1, 0);
            if (reserved == hint) {
                user_size += driveclub_size;
                LOG_INFO(Kernel_Vmm, "BACHATA_DRIVECLUB_HIGH_DMEM reserved {:#x}-{:#x}",
                         driveclub_begin, driveclub_end);
            } else if (reserved != MAP_FAILED) {
                munmap(reserved, driveclub_size);
            }
        }
        auto* virtual_base = reinterpret_cast<u8*>(SYSTEM_MANAGED_MIN);
        system_managed_base = virtual_base;""")

    memory = "core/memory.cpp"
    edit(memory, """    // If the requested address is beyond the maximum our code can handle, throw an assert
    ASSERT_MSG(IsValidMapping(virtual_addr), "Input address {:#x} is out of bounds", virtual_addr);""",
         """    // Report exhaustion for a non-fixed hint beyond the reservation.
    if (virtual_addr >= max_search_address) {
        return -1;
    }""")

    kernel = "core/libraries/kernel/kernel.cpp"
    edit(kernel, "#include <thread>", "#include <array>\n#include <thread>")
    edit(kernel, "namespace Libraries::Kernel {", """#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
namespace Libraries::LibcInternal {
void* FexLibcGuestAllocate(std::size_t size);
}
#endif

namespace Libraries::Kernel {""")
    edit(kernel, "s32 PS4_SYSV_ABI sceKernelGetAllowedSdkVersionOnSystem", """void* PS4_SYSV_ABI sceKernelGetSanitizerMallocReplaceExternal() {
    // Retail libc reads the replacement table before checking the hooks.
    // It needs a valid guest pointer even when all hooks are disabled.
    using ReplacementTable = std::array<u64, 14>;
    static_assert(sizeof(ReplacementTable) == 0x70);
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    static auto* table = [] {
        auto* storage = static_cast<ReplacementTable*>(
            Libraries::LibcInternal::FexLibcGuestAllocate(sizeof(ReplacementTable)));
        ASSERT_MSG(storage, "Could not allocate guest sanitizer replacement table");
        *storage = {};
        storage->front() = sizeof(ReplacementTable);
        return storage;
    }();
    return table;
#else
    static ReplacementTable table{sizeof(ReplacementTable)};
    return &table;
#endif
}

s32 PS4_SYSV_ABI sceKernelGetAllowedSdkVersionOnSystem""")
    edit(kernel, "                 sceKernelGetSanitizerNewReplaceExternal);",
         """                 sceKernelGetSanitizerNewReplaceExternal);
    LIB_FUNCTION("py6L8jiVAN8", "libkernel", 1, "libkernel",
                 sceKernelGetSanitizerMallocReplaceExternal);""")

    # Vulkan requires the stage bit as well as the feature and size limits.
    # Elden Ring exercises hull and domain shaders in the same pipeline.
    renderer = "video_core/renderer_vulkan/"
    edit(renderer + "vk_instance.h", """    bool IsSubgroupSize64Supported() const {
        return vk13_features.subgroupSizeControl && vk13_props.maxSubgroupSize >= 64;
    }""", """    bool IsSubgroupSize64Supported(vk::ShaderStageFlagBits stage) const {
        return vk13_features.subgroupSizeControl && vk13_props.minSubgroupSize <= 64 &&
               vk13_props.maxSubgroupSize >= 64 &&
               bool(vk13_props.requiredSubgroupSizeStages & stage);
    }""")
    edit(renderer + "vk_graphics_pipeline.cpp",
         "stage.pNext = instance.IsSubgroupSize64Supported() ? &subgroup_size_ci : nullptr;",
         "stage.pNext = instance.IsSubgroupSize64Supported(stage.stage) ? &subgroup_size_ci : nullptr;")
    edit(renderer + "vk_compute_pipeline.cpp",
         ".pNext = instance.IsSubgroupSize64Supported() ? &subgroup_size_ci : nullptr,",
         """.pNext = instance.IsSubgroupSize64Supported(vk::ShaderStageFlagBits::eCompute)
                     ? &subgroup_size_ci : nullptr,""")
