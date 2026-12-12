"""Connect the Android Port's DATX reader to the FEX game's existing mount."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    fs = root / "src/core/file_sys"
    shutil.copyfile(Path(__file__).with_name("driveclub") / "datx.h", fs / "driveclub_archive.h")

    def edit(filename: str, old: str, new: str) -> None:
        path = root / "src" / filename
        data = path.read_text()
        if data.count(old) != 1:
            raise ValueError(f"DRIVECLUB mount anchor changed in {filename}: {old[:90]!r}")
        path.write_text(data.replace(old, new))

    edit("emulator.cpp",
         '#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU\n#include "core/libraries/libc_internal/libc_internal.h"',
         '#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU\n#include "android_saf_bridge.h"\n'
         '#include "common/bachata_title_ids.h"\n#include "core/libraries/libc_internal/libc_internal.h"')
    edit("emulator.cpp", "    game_info.game_serial = id;",
         """    game_info.game_serial = id;
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    BachataSaf::SetDirectorySnapshots(BachataCompat::IsDriveclub(id));
#endif""")

    edit("core/file_sys/fs.h", "#include <memory>", "#include <map>\n#include <memory>")
    edit("core/file_sys/fs.h", "class MntPoints {", """namespace DriveclubArchive {
class DatxIndex;
}

class MntPoints {""")
    edit("core/file_sys/fs.h", "    std::vector<MntPair> m_mnt_pairs;", """    std::vector<MntPair> m_mnt_pairs;
    std::unique_ptr<IFile> OpenDriveclubPack(std::string_view path);
    void ResetDriveclubArchive();
    std::map<std::string, std::shared_ptr<const DriveclubArchive::DatxIndex>> driveclub_indices;
    std::map<std::string, std::shared_ptr<const std::vector<u8>>> driveclub_packs;
    size_t driveclub_pack_bytes{};
    u64 driveclub_mount_generation{};
""")
    edit("core/file_sys/fs.cpp", '#include "core/file_sys/fs.h"',
         '#include "core/file_sys/fs.h"\n#include "core/file_sys/driveclub_archive.h"\n'
         '#include "common/bachata_title_ids.h"\n#include "common/elf_info.h"')

    for anchor, condition in (
        ("    m_mnt_pairs.emplace_back(host_folder, guest_folder_sanitized, read_only, std::move(stack));",
         "eligible_for_overlays"),
        ("    m_mnt_pairs.emplace_back(backing, alias, true, stack);", 'alias == "/app0" || alias == "/hostapp"'),
        ("    m_mnt_pairs.erase(it, m_mnt_pairs.end());",
         'guest_folder_sanitized == "/app0" || guest_folder_sanitized == "/hostapp"'),
        ("    m_mnt_pairs.clear();", None),
    ):
        call = f"if ({condition}) ResetDriveclubArchive();" if condition else "ResetDriveclubArchive();"
        edit("core/file_sys/fs.cpp", anchor, anchor + "\n    " + call)

    edit("core/file_sys/fs.cpp", "bool MntPoints::Exists(std::string_view guest_path) {", METHODS +
         "\nbool MntPoints::Exists(std::string_view guest_path) {")
    edit("core/file_sys/fs.cpp", """    return BachataSaf::StatPath(*corrected);
#else
    return false;
#endif
}""", """    if (BachataSaf::StatPath(*corrected)) return true;
#endif
    return UsesDriveclubArchive(*corrected) && Open(*corrected) != nullptr;
}""")
    edit("core/file_sys/fs.cpp", """        return OpenSafGuestFile(*corrected);
    }
#endif
    return nullptr;
}""", """        if (!UsesDriveclubArchive(*corrected)) return OpenSafGuestFile(*corrected);
        if (auto file = OpenSafGuestFile(*corrected)) return file;
    }
#endif
    return !writable && UsesDriveclubArchive(*corrected) ? OpenDriveclubPack(*corrected) : nullptr;
}""")


METHODS = r'''
static bool UsesDriveclubArchive(std::string_view path) {
    if (!BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial())) return false;
    if (!path.starts_with("/app0/") && !path.starts_with("/hostapp/")) return false;
    const auto extension = DriveclubArchive::CanonicalName(path.substr(path.size() - 4));
    return extension == ".RPK" || extension == ".SMD";
}

// These mounts describe an immutable game library during a session. Open
// handles retain their extracted entry after the underlying mount is replaced.
void MntPoints::ResetDriveclubArchive() {
    driveclub_indices.clear();
    driveclub_packs.clear();
    driveclub_pack_bytes = 0;
    ++driveclub_mount_generation;
}

std::unique_ptr<IFile> MntPoints::OpenDriveclubPack(std::string_view path) {
    using namespace DriveclubArchive;
    const auto split = path.find('/', 1) + 1;
    const std::string prefix{path.substr(0, split)};
    const auto name = CanonicalName(path.substr(split));
    const auto key = prefix + name;
    std::shared_ptr<const DatxIndex> index;
    u64 generation{};
    {
        std::scoped_lock lock{m_mutex};
        if (const auto found = driveclub_packs.find(key); found != driveclub_packs.end())
            return std::make_unique<Entry>(found->second);
        if (const auto found = driveclub_indices.find(prefix); found != driveclub_indices.end())
            index = found->second;
        generation = driveclub_mount_generation;
    }
    if (!index) {
        auto file = Open(prefix + "game.ndx");
        if (!file || !(index = DatxIndex::Read(*file))) return {};
        std::scoped_lock lock{m_mutex};
        if (generation != driveclub_mount_generation) return {};
        index = driveclub_indices.try_emplace(prefix, index).first->second;
    }
    const auto* entry = index->Find(name);
    if (!entry) return {};
    char volume[24];
    std::snprintf(volume, sizeof(volume), "game%03u.dat", entry->volume);
    auto data = Open(prefix + volume);
    if (!data) return {};
    auto bytes = ReadPack(*data, index->ChunkSize(), *entry);
    if (!bytes) return {};

    auto pack = std::make_shared<const std::vector<u8>>(std::move(*bytes));
    std::scoped_lock lock{m_mutex};
    if (generation != driveclub_mount_generation) return {};
    if (const auto found = driveclub_packs.find(key); found != driveclub_packs.end())
        return std::make_unique<Entry>(found->second);
    if (driveclub_pack_bytes + pack->size() > 2 * MaxPackSize) {
        driveclub_packs.clear();
        driveclub_pack_bytes = 0;
    }
    driveclub_pack_bytes += pack->size();
    driveclub_packs.emplace(key, pack);
    LOG_INFO(Common_Filesystem, "BACHATA_DRIVECLUB_DATX path={} size={}", path, pack->size());
    return std::make_unique<Entry>(std::move(pack));
}
'''
