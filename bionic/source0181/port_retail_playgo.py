"""Read PlayGo through the game mount and implement the retail ports' local package rules."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(name: str, old: str, new: str, count: int = 1) -> None:
        path = src / name
        text = path.read_text()
        if text.count(old) != count:
            raise ValueError(f"Retail PlayGo anchor changed in {name}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    header = "core/file_format/playgo_chunk.h"
    edit(header, '#include "common/io_file.h"', '#include "core/file_sys/ifile.h"')
    edit(header, """    bool Open(const std::filesystem::path& filepath);
    bool LoadChunks(const Common::FS::IOFile& file);""",
         """    bool Open(Core::FileSys::IFile& file);
    void LoadDriveclubChunks(Core::FileSys::IFile* file);
    bool IsDriveclubPackage() const { return driveclub_package; }
    bool installed_locally{};
    u32 ChunkCount() const {
        if (driveclub_package) return driveclub_chunk_count ? driveclub_chunk_count : 1;
        return chunks.empty() && installed_locally ? 1 : chunks.size();
    }
    bool HasMetadata() const { return playgoHeader.file_size != 0; }
    bool HasChunk(OrbisPlayGoChunkId id) const {
        return (driveclub_package && !driveclub_chunk_count) || id < ChunkCount();
    }""")
    edit(header, """private:
    bool load_chunk_data(const Common::FS::IOFile& file, const chunk_t chunk, std::string& data);

private:
    PlaygoHeader playgoHeader;""", """private:
    PlaygoHeader playgoHeader{};
    bool driveclub_package{};
    u16 driveclub_chunk_count{};""")
    (src / "core/file_format/playgo_chunk.cpp").write_text(PARSER)

    service = "core/libraries/playgo/playgo.cpp"
    edit(service, 'static std::unique_ptr<PlaygoFile> playgo;',
         '''static std::unique_ptr<PlaygoFile> playgo;

static bool IsRetailPackage(std::string_view serial, Core::FileSys::MntPoints& mount) {
    const auto has_file = [&](std::string_view name) {
        auto file = mount.Open(name);
        return file && file->Size() != 0;
    };
    if (BachataCompat::IsDriveclub(serial)) {
        return has_file("/app0/game.ndx") && has_file("/app0/game000.dat");
    }
    if (BachataCompat::IsSpiderMan(serial)) {
        return has_file("/app0/asset_archive/toc") && has_file("/app0/asset_archive/dag");
    }
    if (BachataCompat::IsEldenRing(serial)) {
        // The Android port supports both loose assets and the original data archives.
        return (has_file("/app0/data0.bhd") && has_file("/app0/data0.bdt")) ||
               (has_file("/app0/shader/speedtree.shaderbdlebnd.dcx") &&
                has_file("/app0/material/allmaterial.matbinbnd.dcx"));
    }
    return false;
}

static bool BadHandle(OrbisPlayGoHandle handle) {
    return handle != PlaygoHandle ||
           (playgo && playgo->IsDriveclubPackage() && handle != playgo->handle);
}''')
    edit(service, """    if(!param) return ORBIS_PLAYGO_ERROR_BAD_POINTER;
    LOG_INFO(Lib_PlayGo, "called, bufSize = {}", param->bufSize);
    if (param->bufAddr == nullptr) {
        return ORBIS_PLAYGO_ERROR_BAD_POINTER;
    }
    if (param->bufSize < 0x200000) {
        return ORBIS_PLAYGO_ERROR_BAD_SIZE;
    }
    if (playgo) {""", """    auto* mnt = Common::Singleton<Core::FileSys::MntPoints>::Instance();
    const auto serial = Common::ElfInfo::Instance().GameSerial();
    const bool installed = IsRetailPackage(serial, *mnt);
    const bool driveclub = installed && BachataCompat::IsDriveclub(serial);
    if (!driveclub) {
        if (!param || !param->bufAddr) return ORBIS_PLAYGO_ERROR_BAD_POINTER;
        if (param->bufSize < 0x200000) return ORBIS_PLAYGO_ERROR_BAD_SIZE;
    }
    if (playgo) {""")
    edit(service, """    auto* mnt = Common::Singleton<Core::FileSys::MntPoints>::Instance();
    const auto file_path = mnt->GetHostPath("/app0/sce_sys/playgo-chunk.dat");
    if (!playgo->Open(file_path)) {
        LOG_WARNING(Lib_PlayGo, "Could not open PlayGo file");
    }""", """    auto file = mnt->Open("/app0/sce_sys/playgo-chunk.dat");
    playgo->installed_locally = installed;
    if (driveclub) {
        playgo->LoadDriveclubChunks(file.get());
    } else if (file && !playgo->Open(*file)) {
        LOG_WARNING(Lib_PlayGo, "Invalid PlayGo metadata");
    }""")
    edit(service, 'LOG_INFO(Lib_PlayGo,"BACHATA_PLAYGO_PACKAGE chunks={} language={} mask={:#x}",playgo->chunks.size(),system_lang,playgo->langMask);',
         'LOG_INFO(Lib_PlayGo, "BACHATA_PLAYGO_PACKAGE chunks={} language={} mask={:#x}",\n'
         '             playgo->ChunkCount(), system_lang, playgo->langMask);')
    edit(service, "    if (handle != PlaygoHandle) {", "    if (BadHandle(handle)) {", count=11)
    edit(service, "    if (handle != 1) {", "    if (BadHandle(handle)) {")
    edit(service, "    if (param) {",
         "    if (param && !(playgo && playgo->IsDriveclubPackage())) {")
    edit(service, """    LOG_INFO(Lib_PlayGo, "called");

    if (BadHandle(handle)) {
        return ORBIS_PLAYGO_ERROR_BAD_HANDLE;
    }
    if (outSpeed == nullptr) {""", """    if (BadHandle(handle)) {
        return ORBIS_PLAYGO_ERROR_BAD_HANDLE;
    }
    if (playgo && playgo->IsDriveclubPackage()) {
        if (outSpeed) *outSpeed = OrbisPlayGoInstallSpeed::Full;
        return ORBIS_OK;
    }
    LOG_INFO(Lib_PlayGo, "called");
    if (outSpeed == nullptr) {""")
    edit(service, """    LOG_INFO(Lib_PlayGo, "called");

    if (BadHandle(handle)) {
        return ORBIS_PLAYGO_ERROR_BAD_HANDLE;
    }
    if (chunkIds == nullptr) {""", """    if (BadHandle(handle)) {
        return ORBIS_PLAYGO_ERROR_BAD_HANDLE;
    }
    if (playgo && playgo->IsDriveclubPackage()) return ORBIS_OK;
    LOG_INFO(Lib_PlayGo, "called");
    if (chunkIds == nullptr) {""")
    edit(service, """    LOG_INFO(Lib_PlayGo, "called");

    if (BadHandle(handle)) {
        return ORBIS_PLAYGO_ERROR_BAD_HANDLE;
    }
    if (!playgo) {
        return ORBIS_PLAYGO_ERROR_NOT_INITIALIZED;
    }

    switch (speed) {""", """    if (BadHandle(handle)) {
        return ORBIS_PLAYGO_ERROR_BAD_HANDLE;
    }
    if (!playgo) {
        return ORBIS_PLAYGO_ERROR_NOT_INITIALIZED;
    }
    if (playgo->IsDriveclubPackage()) return ORBIS_OK;
    LOG_INFO(Lib_PlayGo, "called");
    switch (speed) {""")
    edit(service, "    playgo->langMask = languageMask;",
         "    if (!playgo->IsDriveclubPackage()) playgo->langMask = languageMask;")
    edit(service, """    playgo.reset();
    return ORBIS_OK;""", """    if (playgo->IsDriveclubPackage() && playgo->handle == 0) {
        return ORBIS_PLAYGO_ERROR_NOT_INITIALIZED;
    }
    playgo.reset();
    return ORBIS_OK;""")
    edit(service, "            outLoci[i] = OrbisPlayGoLocus::NotDownloaded;",
         "            if (!playgo->IsDriveclubPackage()) outLoci[i] = OrbisPlayGoLocus::NotDownloaded;")
    edit(service, "    outProgress->progressSize = 0;", """    if (playgo->IsDriveclubPackage()) {
        for (u32 i = 0; i < numberOfEntries; ++i) {
            if (!playgo->HasChunk(chunkIds[i])) return ORBIS_PLAYGO_ERROR_BAD_CHUNK_ID;
        }
        *outProgress = {1, 1};
        return ORBIS_OK;
    }

    outProgress->progressSize = 0;""")
    edit(service, """    if (playgo->GetPlaygoHeader().file_size == 0) {
        *outEntries = 0;
        return ORBIS_OK;
    }

    if (outChunkIdList == nullptr) {
        *outEntries = playgo->chunks.size();
        return ORBIS_OK;
    }

    if (numberOfEntries > playgo->chunks.size()) {
        numberOfEntries = playgo->chunks.size();
    }""", """    if (!playgo) return ORBIS_PLAYGO_ERROR_NOT_INITIALIZED;
    if (outChunkIdList == nullptr) {
        *outEntries = playgo->ChunkCount();
        return ORBIS_OK;
    }
    numberOfEntries = std::min(numberOfEntries, playgo->ChunkCount());""")
    edit(service, "if (playgo->GetPlaygoHeader().file_size == 0)",
         "if (!playgo->HasMetadata() && !playgo->installed_locally)", count=3)
    edit(service, "if (chunkIds[i] < playgo->chunks.size())", "if (playgo->HasChunk(chunkIds[i]))")
    edit(service, """        if (chunk_id < playgo->chunks.size()) {
            total_size += playgo->chunks[chunk_id].total_size;
        } else {
            return ORBIS_PLAYGO_ERROR_BAD_CHUNK_ID;
        }""", """        if (!playgo->HasChunk(chunk_id)) return ORBIS_PLAYGO_ERROR_BAD_CHUNK_ID;
        total_size += chunk_id < playgo->chunks.size() ? playgo->chunks[chunk_id].total_size : 1;""")
    edit(service, "if(BachataBoot::InstalledPackageTitle(Common::ElfInfo::Instance().GameSerial()))",
         "if (playgo->installed_locally || BachataBoot::InstalledPackageTitle(Common::ElfInfo::Instance().GameSerial()))")
    edit(service, """    if(BachataBoot::InstalledPackageTitle(Common::ElfInfo::Instance().GameSerial()) &&
       playgo->GetPlaygoHeader().file_size && !playgo->chunks.empty()) {""",
         """    if (playgo->installed_locally ||
        (BachataBoot::InstalledPackageTitle(Common::ElfInfo::Instance().GameSerial()) &&
         playgo->HasMetadata() && !playgo->chunks.empty())) {""")
    edit(service, '#include "playgo.h"', '#include <algorithm>\n\n#include "playgo.h"')
    disc = "core/libraries/disc_map/disc_map.cpp"
    edit(disc, '#include "common/logging/log.h"',
         '#include "common/logging/log.h"\n#include "common/bachata_compat_profile.h"')
    edit(disc, "    // BACHATA_SHARED_IO_DISC_MAP:",
         """    if (BachataCompat::Driveclub()) {
        // The Android DRIVECLUB runtime returns a local request for this NID.
        // IsRequestOnHDD and the bitmap queries retain NO_BITMAP_INFO.
        if (flags) *flags = 0;
        if (ret1) *ret1 = 0;
        if (ret2) *ret2 = 0;
        return ORBIS_OK;
    }
    // BACHATA_SHARED_IO_DISC_MAP:""")


PARSER = r'''// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <array>
#include <cstring>
#include <span>
#include "playgo_chunk.h"

void PlaygoFile::LoadDriveclubChunks(Core::FileSys::IFile* file) {
    // The DRIVECLUB port only needs the chunk count from the installed package.
    driveclub_package = true;
    driveclub_chunk_count = 0;
    std::array<u8, 12> header{};
    if (file && file->Read(header.data(), header.size()) == s64(header.size())) {
        driveclub_chunk_count = u16(header[10]) | (u16(header[11]) << 8);
    }
}

bool PlaygoFile::Open(Core::FileSys::IFile& file) {
    // The same parser serves local files, archives and remote SAF documents.
    playgoHeader = {};
    chunks.clear();
    PlaygoHeader header{};
    if (file.Read(&header, sizeof(header)) != s64(sizeof(header)) || header.magic != PLAYGO_MAGIC ||
        header.file_size < sizeof(header) || header.file_size > file.Size() ||
        header.file_size > 32 * 1024 * 1024 ||
        header.chunk_count > 1000 || header.mchunk_count > 8000) return false;

    const auto read_section = [&](chunk_t section, std::vector<u8>& bytes) {
        if (section.offset > header.file_size || section.length > header.file_size - section.offset)
            return false;
        bytes.resize(section.length);
        return bytes.empty() || (file.Seek(section.offset, Common::FS::SeekOrigin::SetOrigin) &&
                                 file.Read(bytes.data(), bytes.size()) == s64(bytes.size()));
    };
    std::vector<u8> attributes, references, labels, extents;
    if (!read_section(header.chunk_attrs, attributes) ||
        !read_section(header.chunk_mchunks, references) ||
        !read_section(header.chunk_labels, labels) || !read_section(header.mchunk_attrs, extents) ||
        attributes.size() / sizeof(playgo_chunk_attr_entry_t) < header.chunk_count ||
        extents.size() / sizeof(playgo_mchunk_attr_entry_t) < header.mchunk_count) return false;

    std::vector<PlaygoChunk> decoded;
    decoded.reserve(header.chunk_count);
    for (u32 i = 0; i < header.chunk_count; ++i) {
        playgo_chunk_attr_entry_t attr{};
        std::memcpy(&attr, attributes.data() + i * sizeof(attr), sizeof(attr));
        if (attr.label_offset >= labels.size() || attr.mchunks_offset > references.size() ||
            attr.mchunk_count > (references.size() - attr.mchunks_offset) / sizeof(u16)) return false;
        const auto label = std::span(labels).subspan(attr.label_offset);
        const auto end = std::ranges::find(label, 0);
        if (end == label.end()) return false;

        u64 bytes = 0;
        for (u32 j = 0; j < attr.mchunk_count; ++j) {
            u16 index;
            std::memcpy(&index, references.data() + attr.mchunks_offset + j * sizeof(index), sizeof(index));
            if (index >= header.mchunk_count) return false;
            playgo_mchunk_attr_entry_t extent{};
            std::memcpy(&extent, extents.data() + index * sizeof(extent), sizeof(extent));
            bytes += extent.size.size;
        }
        decoded.push_back({attr.req_locus, attr.language_mask, bytes,
                           std::string(reinterpret_cast<const char*>(label.data()), end - label.begin())});
    }
    chunks = std::move(decoded);
    playgoHeader = header;
    return true;
}
'''
