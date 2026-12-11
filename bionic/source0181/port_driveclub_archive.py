"""Use the DRIVECLUB DATX bootstrap packs through the existing game mount."""
from pathlib import Path


def apply(root: Path) -> None:
    fs = root / "src/core/file_sys"
    (fs / "driveclub_archive.h").write_text(ARCHIVE)
    target = fs / "fs.cpp"
    source = target.read_text()

    def replace(anchor: str, substitute: str) -> None:
        nonlocal source
        if source.count(anchor) != 1:
            raise ValueError(f"DRIVECLUB mount anchor changed: {anchor[:90]!r}")
        source = source.replace(anchor, substitute)

    replace('#include "core/file_sys/fs.h"',
            '#include "core/file_sys/fs.h"\n#include "core/file_sys/driveclub_archive.h"\n'
            '#include "common/bachata_title_ids.h"\n#include "common/elf_info.h"')
    header = fs / "fs.h"
    state = "    std::vector<MntPair> m_mnt_pairs;"
    contents = header.read_text()
    if contents.count(state) != 1:
        raise ValueError("DRIVECLUB mount state changed")
    header.write_text(contents.replace(state, state + "\n" +
        "    std::map<std::string, std::shared_ptr<const std::vector<u8>>> driveclub_packs;\n"
        "    u64 driveclub_mount_generation{};"))
    if '#include <map>' not in contents:
        header.write_text(header.read_text().replace('#pragma once', '#pragma once\n#include <map>', 1))
    for anchor in (
        "    m_mnt_pairs.emplace_back(host_folder, guest_folder_sanitized, read_only, std::move(stack));",
        "    m_mnt_pairs.emplace_back(backing, alias, true, stack);",
        "    m_mnt_pairs.erase(it, m_mnt_pairs.end());",
        "    m_mnt_pairs.clear();",
    ):
        replace(anchor, anchor + "\n    driveclub_packs.clear();\n    ++driveclub_mount_generation;")
    replace('bool MntPoints::Exists(std::string_view guest_path) {', '''static bool UsesDriveclubArchive(std::string_view path) {
    if (!BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial())) return false;
    if (!path.starts_with("/app0/") && !path.starts_with("/hostapp/")) return false;
    const auto name = path.substr(path.find('/', 1) + 1);
    return name == "global.rpk" || name == "post.rpk";
}

bool MntPoints::Exists(std::string_view guest_path) {''')
    replace('''    return BachataSaf::StatPath(*corrected);
#else
    return false;
#endif
}''', '''    if (BachataSaf::StatPath(*corrected)) return true;
#endif
    return UsesDriveclubArchive(*corrected) && Open(*corrected) != nullptr;
}''')
    replace('''        return OpenSafGuestFile(*corrected);
    }
#endif
    return nullptr;
}''', '''        if (!UsesDriveclubArchive(*corrected)) return OpenSafGuestFile(*corrected);
        if (auto saf_file = OpenSafGuestFile(*corrected)) return saf_file;
    }
#endif
    if (!writable && UsesDriveclubArchive(*corrected)) {
        u64 generation;
        {
            std::scoped_lock lock{m_mutex};
            if (const auto it = driveclub_packs.find(*corrected); it != driveclub_packs.end()) {
                return std::make_unique<DriveclubArchive::Entry>(it->second);
            }
            generation = driveclub_mount_generation;
        }
        const auto split = corrected->rfind('/') + 1;
        const auto prefix = corrected->substr(0, split);
        auto bytes = DriveclubArchive::ReadPack(std::string_view(*corrected).substr(split),
                                               [&](std::string_view name) {
            return Open(prefix + std::string(name));
        });
        if (bytes) {
            auto pack = std::make_shared<const std::vector<u8>>(std::move(*bytes));
            std::scoped_lock lock{m_mutex};
            if (generation != driveclub_mount_generation) return nullptr;
            const auto [it, inserted] = driveclub_packs.try_emplace(*corrected, pack);
            if (inserted) LOG_INFO(Common_Filesystem, "BACHATA_DRIVECLUB_DATX path={} size={}",
                                   *corrected, pack->size());
            return std::make_unique<DriveclubArchive::Entry>(it->second);
        }
    }
    return nullptr;
}''')
    target.write_text(source)


ARCHIVE = r'''// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <limits>
#include <span>
#include <vector>
#include "core/file_sys/ifile.h"

namespace Core::FileSys::DriveclubArchive {

inline u32 Read32(const u8* p) {
    return u32(p[0]) | u32(p[1]) << 8 | u32(p[2]) << 16 | u32(p[3]) << 24;
}

inline u64 Read64(const u8* p) {
    return Read32(p) | u64(Read32(p + 4)) << 32;
}

// Archive hash and DATX/DATF layout from the Port's launcher/datx.cpp.
inline u32 PackNameHash(std::string_view name, u32 a, u32 b) {
    u32 result = 0;
    for (const unsigned char c : name) {
        const u32 upper = c >= 'a' && c <= 'z' ? c - ('a' - 'A') : c;
        a = (a * b) % 0x7ffffffeu;
        result = (result * a + upper) % 0x7fffffffu;
    }
    return result;
}

inline bool ExpandLz4(std::span<const u8> input, std::span<u8> output) {
    size_t read = 0, written = 0;
    const auto extend = [&](size_t& count) {
        if (count != 15) return true;
        u8 next;
        do {
            if (read == input.size()) return false;
            next = input[read++];
            count += next;
        } while (next == 255);
        return true;
    };
    while (read < input.size()) {
        const u8 token = input[read++];
        size_t literal = token >> 4;
        if (!extend(literal) || literal > input.size() - read ||
            literal > output.size() - written) return false;
        std::copy_n(input.begin() + read, literal, output.begin() + written);
        read += literal;
        written += literal;
        if (read == input.size()) break;
        if (input.size() - read < 2) return false;
        const size_t distance = input[read] | size_t(input[read + 1]) << 8;
        read += 2;
        size_t match = token & 15;
        if (!extend(match) || distance == 0 || distance > written ||
            match + 4 > output.size() - written) return false;
        for (size_t i = 0; i < match + 4; ++i, ++written)
            output[written] = output[written - distance];
    }
    return written == output.size();
}

template <typename Open>
std::optional<std::vector<u8>> ReadPack(std::string_view name, Open open) {
    auto index = open("game.ndx");
    if (!index || index->Size() < 0x40 || index->Size() > 64 * 1024 * 1024) return {};
    std::vector<u8> ndx(index->Size());
    if (index->Read(ndx.data(), ndx.size()) != s64(ndx.size()) ||
        std::memcmp(ndx.data(), "DATX", 4)) return {};
    const u32 chunk_size = Read32(ndx.data() + 0x24);
    const u32 entries = Read32(ndx.data() + 0x38);
    if (!chunk_size || chunk_size > 0x40000 || !entries || entries > 1000000) return {};
    size_t records = 0x3d + 2 * size_t(ndx[0x3c]);
    if (records + 4 > ndx.size()) return {};
    records += 4 + size_t(Read32(ndx.data() + records));
    if (records + 4 > ndx.size() || Read32(ndx.data() + records) != 0x12345678u) return {};
    records += 4;
    if (entries > (ndx.size() - records) / 32) return {};
    const auto* base = ndx.data() + records;
    const u32 hash = PackNameHash(name, Read32(ndx.data() + 0x18), Read32(ndx.data() + 0x1c));
    u32 lo = 0, hi = entries;
    while (lo < hi) {
        const auto mid = lo + (hi - lo) / 2;
        if (Read32(base + mid * 32 + 12) < hash) lo = mid + 1;
        else hi = mid;
    }
    if (lo >= entries || Read32(base + lo * 32 + 12) != hash) return {};
    const u64 location = Read64(base + lo * 32);
    const u32 size = Read32(base + lo * 32 + 8);
    if (!size || size > 64 * 1024 * 1024) return {};
    constexpr u64 old_layout = (1408492800ull + 11644473600ull) * 10000000ull;
    const bool compact = Read64(ndx.data() + 8) <= old_layout;
    const unsigned number = location & (compact ? 0xff : 0xffff);
    const u64 offset = location >> (compact ? 8 : 16);
    char filename[24];
    std::snprintf(filename, sizeof(filename), "game%03u.dat", number);
    auto volume = open(filename);
    if (!volume) return {};

    std::array<u8, 0x24> header{};
    if (volume->Read(header.data(), header.size()) != s64(header.size()) ||
        std::memcmp(header.data(), "DATF", 4) ||
        std::memcmp(header.data() + 0x20, "CHNK", 4) ||
        Read32(header.data() + 0x1c) != chunk_size) return {};
    const u32 count = Read32(header.data() + 0x18);
    const u64 first = offset / chunk_size;
    const u64 last = (offset + size - 1) / chunk_size;
    if (count == 0 || count > 4000000 || last >= count) return {};
    std::vector<u8> table(count * 4 + 4);
    if (volume->Read(table.data(), table.size()) != s64(table.size()) ||
        std::memcmp(table.data() + count * 4, "DATA", 4)) return {};
    u64 position = header.size() + table.size();
    for (u64 row = 0; row < first; ++row) position += Read32(table.data() + row * 4);
    const auto extent = volume->Size();
    std::vector<u8> output;
    output.reserve(size);
    std::vector<u8> decoded(chunk_size), stored;
    for (u64 row = first; row <= last; ++row) {
        const u32 bytes = Read32(table.data() + row * 4);
        if (position > extent || bytes > extent - position || bytes > 2 * chunk_size + 4) return {};
        if (bytes == 0) {
            std::ranges::fill(decoded, 0);
        } else {
            stored.resize(bytes);
            if (!volume->Seek(position, Common::FS::SeekOrigin::SetOrigin) ||
                volume->Read(stored.data(), bytes) != bytes) return {};
            if (bytes == chunk_size) std::ranges::copy(stored, decoded.begin());
            else if (bytes <= 4 || Read32(stored.data()) != chunk_size ||
                     !ExpandLz4(std::span{stored}.subspan(4), decoded)) return {};
        }
        position += bytes;
        const u32 begin = row == first ? offset % chunk_size : 0;
        const u32 end = row == last ? (offset + size - 1) % chunk_size + 1 : chunk_size;
        output.insert(output.end(), decoded.begin() + begin, decoded.begin() + end);
    }
    if (output.size() != size) return {};
    return output;
}

class Entry final : public IFile {
public:
    explicit Entry(std::shared_ptr<const std::vector<u8>> bytes) : bytes(std::move(bytes)) {}
    s64 Read(void* dst, u64 size) override {
        size = position < bytes->size() ? std::min<u64>(size, bytes->size() - position) : 0;
        if (!size) return 0;
        std::memcpy(dst, bytes->data() + position, size);
        position += size;
        return size;
    }
    s64 Write(const void*, u64) override { return -1; }
    bool Seek(s64 offset, Common::FS::SeekOrigin origin) override {
        using Common::FS::SeekOrigin;
        const s64 base = origin == SeekOrigin::End ? bytes->size() :
            origin == SeekOrigin::CurrentPosition ? position : 0;
        if (offset < -base || offset > std::numeric_limits<s64>::max() - base) return false;
        position = base + offset;
        return true;
    }
    u64 Tell() const override { return position; }
    u64 Size() const override { return bytes->size(); }
    bool Flush() override { return true; }
    bool IsOpen() const override { return true; }

private:
    std::shared_ptr<const std::vector<u8>> bytes;
    u64 position{};
};

} // namespace Core::FileSys::DriveclubArchive
'''
