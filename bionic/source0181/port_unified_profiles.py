"""Keep Android/FEX title differences within the shared source-built core."""
from pathlib import Path
import struct


def apply(root: Path):
    src = root / "src"

    def edit(file, old, new, count=1):
        path = src / file
        content = path.read_text()
        if content.count(old) != count:
            raise ValueError(f"Unified profile anchor changed in {file}: {old[:90]!r}")
        path.write_text(content.replace(old, new))

    boot = "core/loader/tlou_boot_groups.h"
    stub = bytes.fromhex("4d8b741f985048b807000000010000004939c65875065fe9")
    stub += struct.pack("<i", 0xA625B0 - (0xC9FC61 + len(stub) + 4))
    stub += bytes.fromhex("c39090")
    assert len(stub) == 31
    # Preserve low valid pointers in the unified address space. Only skip the
    # proven sentinel. The original skip target restores rdi before the loop.
    edit(boot, "inline constexpr int Profile", f"""inline int active_profile = 0;
inline constexpr std::array<Patch, 2> animation111{{{{
    {{0xA623D3, "4d8b741f98", "e889d82300"}},
    {{0xC9FC61, "{'90' * 31}", "{stub.hex()}"}},
}}}};
inline constexpr int Profile""")
    edit(boot, """bool Apply(int profile, std::span<std::uint8_t> image, Mapped mapped) {
    const std::span<const Patch> rows = profile == 100 ? std::span<const Patch>{v100} :
        profile == 111 ? std::span<const Patch>{v111} : std::span<const Patch>{};""",
         """bool ApplyRows(std::span<const Patch> rows, std::span<std::uint8_t> image, Mapped mapped) {""")
    edit(boot, "} // namespace BachataTlouBoot", """template<class Mapped>
bool Apply(int profile, std::span<std::uint8_t> image, Mapped mapped) {
    if (profile == 100) return ApplyRows(v100, image, mapped);
    if (profile == 111) return ApplyRows(v111, image, mapped);
    return false;
}
} // namespace BachataTlouBoot""")
    module = "core/module.cpp"
    edit(module, '#include "core/loader/tlou_boot_groups.h"',
         '#include "core/loader/tlou_boot_groups.h"\n#include "common/bachata_compat_profile.h"')
    edit(module, """    if (name == "eboot.bin" && source &&
        Common::ElfInfo::Instance().GameSerial() == "CUSA00552") {""",
         """    if (name == "eboot.bin" && source &&
        BachataCompat::IsTlou(Common::ElfInfo::Instance().GameSerial())) {
        BachataTlouBoot::active_profile = 0;""")
    edit(module, """            const auto profile = BachataTlouBoot::Profile(tlou_digest);""",
         """            const auto profile = BachataTlouBoot::Profile(tlou_digest);
            BachataTlouBoot::active_profile = profile;""")
    edit(module, """            const bool applied = BachataTlouBoot::Apply(profile,
                std::span{reinterpret_cast<u8*>(base_virtual_addr), static_cast<size_t>(MemoryPatcher::g_eboot_image_size)}, mapped);""",
         """            const std::span image{reinterpret_cast<u8*>(base_virtual_addr),
                                  static_cast<size_t>(MemoryPatcher::g_eboot_image_size)};
            const bool applied = BachataTlouBoot::Apply(profile, image, mapped);
            if (profile == 111 &&
                BachataTlouBoot::ApplyRows(BachataTlouBoot::animation111, image, mapped)) {
                LOG_INFO(Loader, "BACHATA_PATCH_GROUP_APPLIED name=invalid-animation-output-pointer writes=2 expected=verified");
            }""")

    patcher = "common/memory_patcher.cpp"
    edit(patcher, '#include "common/elf_info.h"',
         '#include "common/elf_info.h"\n#include "common/bachata_title_ids.h"\n#include "core/loader/tlou_boot_groups.h"')
    edit(patcher, "std::string CurrentAppVersion() {", """std::string CurrentAppVersion() {
    if (BachataCompat::IsTlou(g_game_serial)) {
        if (BachataTlouBoot::active_profile == 111) return "01.11";
        if (BachataTlouBoot::active_profile == 100) return "01.00";
    }""")
    edit("common/memory_patcher.h", "    bool require_all_expected{false};",
         "    bool require_all_expected{false};\n    bool require_verified_executable{false};\n    std::string resolution_group;")
    edit(patcher, "    if (!version_matches) return reject(\"app version mismatch\");", """    if (!version_matches) return reject("app version mismatch");
    if (def.require_verified_executable &&
        (!BachataCompat::IsTlou(g_game_serial) || BachataTlouBoot::active_profile != 111))
        return reject("unverified TLOU executable");
    if (!def.resolution_group.empty() && choices.applied_internal_resolution)
        return reject("select one internal resolution");""")
    edit(patcher, "    std::unordered_set<std::string> ambiguous;",
         "    std::unordered_set<std::string> ambiguous;\n    mutable bool applied_internal_resolution{};")
    edit(patcher, '    LOG_INFO(Loader, "BACHATA_PATCH_GROUP_APPLIED name={} writes={} expected=verified",',
         '''    if (!def.resolution_group.empty()) choices.applied_internal_resolution = true;
    LOG_INFO(Loader, "BACHATA_PATCH_GROUP_APPLIED name={} writes={} expected=verified",''')
    for line in ('        def.require_all_expected = it->attribute("RequireAllExpected").as_bool(false);',
                 "            def.require_all_expected = true;"):
        indent = line[:len(line) - len(line.lstrip())]
        edit(patcher, line, line + "\n" + indent +
             'def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);\n' +
             indent + 'def.resolution_group = it->attribute("GuestResolution").value();')
    edit(patcher, "        const bool version_matches = metadata_app_ver == app_version;",
         """        const bool version_matches = metadata_app_ver == app_version;
        if (!version_matches && it->attribute("StrictAppVersion").as_bool(false)) continue;""")

    playgo = "core/libraries/playgo/bachata_installed_package.h"
    edit(playgo, "#pragma once", '#pragma once\n#include "common/bachata_title_ids.h"')
    edit(playgo, """    return serial=="CUSA00552"||serial=="CUSA00557"||
           serial=="CUSA00004"||serial=="CUSA00223";""",
         """    return BachataCompat::IsTlou(serial) || BachataCompat::IsIss(serial);""")

    # The Android ports submit the mandatory wait directly when the cached
    # value is insufficient. Vulkan still validates the exact requested tick.
    edit("video_core/renderer_vulkan/vk_semaphore.cpp", """    // Update the GPU tick and try again
    Refresh();
    if (IsFree(tick)) {
        return;
    }""", """#ifndef __ANDROID__
    Refresh();
    if (IsFree(tick)) {
        return;
    }
#endif""")

    from port_sotc_page_owner import apply as page_owner
    from port_sotc_staging_classes import apply as staging_classes
    from port_sotc_stall_progress import apply as stall_progress
    from port_sotc_fence_publication import apply as fence_publication
    from port_sotc_load_flush import apply as load_flush

    page_owner(root)
    staging_classes(root)
    # Fence integration keeps the existing current-core End-of-Pipe hook.
    fence_publication(root)
    stall_progress(root)
    load_flush(root)
    from port_additional_title_compat import apply as apply_additional_titles
    apply_additional_titles(root)
    from port_retail_title_parity import apply as apply_retail_title_parity
    apply_retail_title_parity(root)
    from port_driveclub_rendering import apply as apply_driveclub_rendering
    apply_driveclub_rendering(root)
    from port_daedalus_shader_interfaces import apply as apply_daedalus_shader_interfaces
    from port_daedalus_pm4 import apply as apply_daedalus_pm4
    from port_elden_effects import apply as apply_elden_effects
    from port_spiderman_shader import apply as apply_spiderman_shader
    from port_daedalus_readbacks import apply as apply_daedalus_readbacks
    from port_daedalus_patch_verification import apply as apply_daedalus_patch_verification
    apply_daedalus_shader_interfaces(root)
    apply_daedalus_pm4(root)
    apply_elden_effects(root)
    apply_spiderman_shader(root)
    apply_daedalus_readbacks(root)
    apply_daedalus_patch_verification(root)
    from port_elden_images import apply as apply_elden_images
    from port_driveclub_engine_patches import apply as apply_driveclub_engine_patches
    apply_elden_images(root)
    from port_elden_exposure import apply as apply_elden_exposure
    apply_elden_exposure(root)
    from port_elden_scatter import apply as apply_elden_scatter
    apply_elden_scatter(root)
    from port_daedalus_depth_pass import apply as apply_daedalus_depth_pass
    apply_daedalus_depth_pass(root)
    from port_driveclub_cube import apply as apply_driveclub_cube
    from port_driveclub_archive import apply as apply_driveclub_archive
    from port_driveclub_rwlock import apply as apply_driveclub_rwlock
    from port_daedalus_idle_retirement import apply as apply_daedalus_idle_retirement
    apply_driveclub_cube(root)
    apply_driveclub_engine_patches(root)
    apply_driveclub_archive(root)
    from port_driveclub_quality import apply as apply_driveclub_quality
    apply_driveclub_quality(root)
    from port_driveclub_font import apply as apply_driveclub_font
    apply_driveclub_font(root)
    apply_driveclub_rwlock(root)
    apply_daedalus_idle_retirement(root)
    from port_retail_playgo import apply as apply_retail_playgo
    from port_spider_staged_readback import apply as apply_spider_staged_readback
    from port_elden_vrs import apply as apply_elden_vrs
    from port_retail_shader_cache import apply as apply_retail_shader_cache
    from port_retail_gpu_scheduling import apply as apply_retail_gpu_scheduling
    apply_retail_playgo(root)
    apply_elden_vrs(root)
    apply_retail_shader_cache(root)
    apply_retail_gpu_scheduling(root)
    from port_retail_descriptors import apply as apply_retail_descriptors
    apply_retail_descriptors(root)
    from port_elden_registry import apply as apply_elden_registry
    apply_elden_registry(root)
    from port_retail_pm4 import apply as apply_retail_pm4
    apply_retail_pm4(root)
    print("BACHATA_UNIFIED_PROFILES_APPLIED")
    from port_drive_temporal import apply as apply_drive_temporal
    apply_drive_temporal(root)
    apply_spider_staged_readback(root)
    from port_spider_fenced_readback import apply as apply_spider_fenced_readback
    apply_spider_fenced_readback(root)
    from port_retail_lifetime import apply as apply_retail_lifetime
    apply_retail_lifetime(root)
    from port_ordered_guest_reads import apply as apply_ordered_guest_reads
    apply_ordered_guest_reads(root)
    from port_driveclub_write_data import apply as apply_driveclub_write_data
    apply_driveclub_write_data(root)
    from port_retail_asc import apply as apply_retail_asc
    apply_retail_asc(root)
