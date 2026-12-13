"""Apply the Port's archive patches through the Bachata XML patch session."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    src = root / "src"
    shutil.copyfile(Path(__file__).with_name("driveclub") / "viewport_quality.h",
                    src / "core/file_sys/driveclub_viewport_quality.h")

    def edit(name, old, new):
        path = src / name
        code = path.read_text()
        if code.count(old) != 1:
            raise ValueError(f"Driveclub quality anchor changed in {name}: {old[:90]!r}")
        path.write_text(code.replace(old, new))

    edit("core/file_sys/fs.h", "    void UnmountAll();", """    void UnmountAll();
    bool ApplyDriveclubQualityPatch(std::string_view preset, std::string& error);""")
    edit("core/file_sys/fs.h", "    u64 driveclub_mount_generation{};", """    u64 driveclub_mount_generation{};
    std::shared_ptr<const std::vector<u8>> driveclub_quality_pack;
    u8 driveclub_quality_mask{};""")
    edit("core/file_sys/fs.cpp", '#include "core/file_sys/driveclub_archive.h"',
         '#include "core/file_sys/driveclub_archive.h"\n'
         '#include "core/file_sys/driveclub_viewport_quality.h"')
    edit("core/file_sys/fs.cpp", "    driveclub_pack_bytes = 0;\n    ++driveclub_mount_generation;",
         """    driveclub_pack_bytes = 0;
    driveclub_quality_pack.reset();
    driveclub_quality_mask = 0;
    ++driveclub_mount_generation;""")
    edit("core/file_sys/fs.cpp", """    return BachataSaf::StatPath(*corrected);
#else
    return false;
#endif""", """    if (BachataSaf::StatPath(*corrected)) return true;
#endif
    if (!DriveclubArchive::IsGlobalPackPath(*corrected)) return false;
    std::scoped_lock lock{m_mutex};
    return driveclub_quality_pack != nullptr;""")
    edit("core/file_sys/fs.cpp", "bool MntPoints::Exists(std::string_view guest_path) {",
         MOUNT_METHOD + "\nbool MntPoints::Exists(std::string_view guest_path) {")
    edit("core/file_sys/fs.cpp", """    const bool writable = mode != Common::FS::FileAccessMode::Read;
    if (writable && mount->read_only) {""", """    const bool writable = mode != Common::FS::FileAccessMode::Read;
    if (!writable && DriveclubArchive::IsGlobalPackPath(*corrected)) {
        std::scoped_lock lock{m_mutex};
        if (driveclub_quality_pack) {
            return std::make_unique<DriveclubArchive::Entry>(driveclub_quality_pack);
        }
    }
    if (writable && mount->read_only) {""")

    edit("core/file_sys/fs.cpp", """    if (!found) {
        return nullptr;
    }
    return std::make_unique<MergedDirectory>(std::move(entries));""", """    if (*corrected == "/app0" || *corrected == "/hostapp") {
        std::scoped_lock lock{m_mutex};
        if (driveclub_quality_pack) {
            found = true;
            const auto already_listed = std::ranges::any_of(entries, [](const DirEntry& entry) {
                return Common::ToLower(entry.name) == "global.rpk";
            });
            if (!already_listed) {
                entries.push_back(DirEntry{"global.rpk", false, driveclub_quality_pack->size()});
            }
        }
    }
    if (!found) {
        return nullptr;
    }
    return std::make_unique<MergedDirectory>(std::move(entries));""")

    edit("common/memory_patcher.h", "    MaskJump32,\n};",
         "    MaskJump32,\n    DriveclubViewportQuality,\n};")
    edit("common/memory_patcher.cpp", '#include "core/memory.h"',
         '#include "core/memory.h"\n#include "core/file_sys/fs.h"')
    edit("common/memory_patcher.cpp", """    if (type == "mask_jump32")
        return PatchLineType::MaskJump32;
    return std::nullopt;""", """    if (type == "mask_jump32")
        return PatchLineType::MaskJump32;
    if (type == "driveclub_viewport_quality")
        return PatchLineType::DriveclubViewportQuality;
    return std::nullopt;""")
    edit("common/memory_patcher.cpp", """    } else {
        line.value = convertValueToHex(type, line.value);
    }""", """    } else if (line.type != PatchLineType::DriveclubViewportQuality) {
        line.value = convertValueToHex(type, line.value);
    }""")
    edit("common/memory_patcher.cpp", """    PatchMask patch_mask = ToPatchMask(line.type);""",
         """    if (line.type == PatchLineType::DriveclubViewportQuality) {
        if (!BachataCompat::IsDriveclub(g_game_serial) || CurrentAppVersion() != "01.28" ||
            def.app_version != "01.28") {
            error = "Driveclub viewport quality requires a supported 01.28 title";
            return false;
        }
        return Common::Singleton<Core::FileSys::MntPoints>::Instance()->ApplyDriveclubQualityPatch(
            line.value, error);
    }

    PatchMask patch_mask = ToPatchMask(line.type);""")
    edit("common/memory_patcher.cpp", """            PatchDefinition def;
            def.name = name;
            if (!ApplyLine(def, line, version_matches, error)) {""", """            PatchDefinition def;
            def.name = name;
            def.app_version = metadata_app_ver;
            if (!ApplyLine(def, line, version_matches, error)) {""")


MOUNT_METHOD = r'''
bool MntPoints::ApplyDriveclubQualityPatch(std::string_view preset, std::string& error) {
    using namespace DriveclubArchive;
    const auto patch = ParseQualityPatch(preset);
    if (!patch) {
        error = "unknown Driveclub viewport quality patch";
        return false;
    }
    const auto bit = static_cast<u8>(*patch);
    std::shared_ptr<const std::vector<u8>> previous;
    u64 generation = 0;
    {
        std::scoped_lock lock{m_mutex};
        if (driveclub_quality_mask & bit) return true;
        previous = driveclub_quality_pack;
        generation = driveclub_mount_generation;
    }

    // runtime_file.c leaves DATX lookup to the guest. Only patch preparation
    // may extract this entry privately when no loose override exists.
    auto file = Open("/app0/global.rpk");
    if (!file) file = OpenDriveclubPack("/app0/global.rpk");
    if (!file || !file->Size() || file->Size() > MaxPackSize) {
        error = "global.rpk missing or outside supported size";
        return false;
    }
    std::vector<u8> bytes(file->Size());
    if (!ReadExactly(*file, bytes)) {
        error = "could not read global.rpk";
        return false;
    }
    if (!ApplyQualityPatch(bytes, *patch, error)) return false;
    auto updated = std::make_shared<const std::vector<u8>>(std::move(bytes));
    {
        std::scoped_lock lock{m_mutex};
        if (generation != driveclub_mount_generation || previous != driveclub_quality_pack) {
            error = "Driveclub mount changed during patch application";
            return false;
        }
        driveclub_quality_pack = std::move(updated);
        driveclub_quality_mask |= bit;
    }
    LOG_INFO(Common_Filesystem, "BACHATA_DRIVECLUB_VIEWPORT_QUALITY applied={}", preset);
    return true;
}
'''
