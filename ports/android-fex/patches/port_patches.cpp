// SPDX-License-Identifier: GPL-2.0-or-later
#include "port_patches.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <cstdlib>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <string_view>
#include <utility>
#include "common/memory_patcher.h"
#include "common/patch_repository.h"
#include "stability_profiles.h"

namespace {
std::string app_version;
std::string guest_resolution;
bool verified_executable;
BachataPatchMapped validate_range;
void* range_context;

std::filesystem::path setting(const char* name) {
    if (const auto* value = std::getenv(name)) return value;
    return {};
}

uint32_t little(const std::string& file, size_t offset, size_t count) {
    uint32_t value = 0;
    for (size_t i = 0; i < count; ++i) value |= uint32_t(uint8_t(file[offset + i])) << (8 * i);
    return value;
}

std::pair<std::string, std::string> read_sfo(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (!input || input.tellg() < 20 || input.tellg() > 1024 * 1024) return {};
    std::string file(static_cast<size_t>(input.tellg()), '\0');
    input.seekg(0);
    if (!input.read(file.data(), file.size()) || file.compare(0, 4, "\0PSF", 4) != 0) return {};
    const auto keys = little(file, 8, 4);
    const auto data = little(file, 12, 4);
    const auto count = little(file, 16, 4);
    if (data > file.size() || keys > data || count > (file.size() - 20) / 16 || 20 + count * 16 > keys)
        return {};
    std::pair<std::string, std::string> identity;
    for (uint32_t i = 0; i < count; ++i) {
        const auto offset = 20 + i * 16;
        const auto key = size_t(keys) + little(file, offset, 2);
        const auto value = size_t(data) + little(file, offset + 12, 4);
        const auto length = little(file, offset + 4, 4);
        if (key >= data || value >= file.size() || length > file.size() - value) continue;
        const auto key_end = file.find('\0', key);
        const auto value_end = file.find('\0', value);
        if (key_end >= data || value_end >= value + length) continue;
        const auto name = std::string_view(file).substr(key, key_end - key);
        if (name == "TITLE_ID") identity.first = file.substr(value, value_end - value);
        if (name == "APP_VER") identity.second = file.substr(value, value_end - value);
    }
    return identity;
}

const StabilityProfile* stability_profile(const std::filesystem::path& app0) {
    const auto sha = PatchRepository::Sha256File(app0 / "eboot.bin");
    if (!sha) return nullptr;
    for (const auto& profile : stability_profiles)
        if (*sha == profile.hash) return &profile;
    return nullptr;
}

void legacy(const std::filesystem::path& runtime, const std::string& title) {
    if (runtime.empty()) return;
    const auto directory = runtime / "user/patches/bachata-official";
    std::error_code error;
    for (const auto& file : std::filesystem::directory_iterator(directory, error)) {
        auto extension = file.path().extension().string();
        std::transform(extension.begin(), extension.end(), extension.begin(),
                       [](unsigned char ch) { return std::tolower(ch); });
        if (extension != ".xml" || !file.is_regular_file()) continue;
        if (!MemoryPatcher::EnumeratePatchTitleIds(file.path()).contains(title)) continue;
        MemoryPatcher::ApplyLegacyPatchesFromXML(file.path());
        return;
    }
}
}

std::string BachataPortAppVersion() { return app_version; }

bool BachataPortMapped(uint64_t offset, uint64_t size) {
    return validate_range && validate_range(range_context, offset, size) != 0;
}

bool BachataPortVerifiedExecutable() { return verified_executable; }

bool BachataPortCanApplyResolution(std::string_view resolution) {
    return guest_resolution.empty() &&
           (resolution == "1280x720" || resolution == "960x540" || resolution == "640x360");
}

void BachataPortSetResolution(std::string_view resolution) {
    guest_resolution = resolution;
    setenv("TLOU_UNIFIED_GUEST_UI", "1", 1);
    setenv("TLOU_EXPECT_SCENE_SIZE", guest_resolution.c_str(), 1);
    setenv("TLOU_EXPECT_HOST_SCENE", guest_resolution.c_str(), 1);
    setenv("GOW3_MOVIE_SIZE", guest_resolution.c_str(), 1);
    setenv("TLOU_MOVIE_NV12_LAYOUT", "1", 1);
    std::fprintf(stderr, "BACHATA_PORT_RESOLUTION internal=%s source=guarded-xml\n", guest_resolution.c_str());
}

extern "C" void bachata_apply_port_patches(void* image, uint64_t size, const char* app0,
                                          BachataPatchMapped mapped, void* context) {
    if (!app0 || !image || !size) return;
    try {
        const std::filesystem::path game = app0;
        auto [title, version] = read_sfo(game / "sce_sys/param.sfo");
        if (!PatchRepository::ValidateCusa(title)) {
            std::fputs("PATCH_SESSION_REJECTED reason=game_metadata_unavailable\n", stderr);
            return;
        }
        const auto* stability = stability_profile(game);
        verified_executable = stability != nullptr;
        guest_resolution.clear();
        if (stability && version != stability->version) {
            std::fprintf(stderr, "PATCH_SESSION_APPVER sfo=%s executable=%s\n", version.c_str(),
                         std::string(stability->version).c_str());
            version = stability->version;
        }
        if (version.empty()) {
            std::fputs("PATCH_SESSION_REJECTED reason=app_version_unavailable\n", stderr);
            return;
        }
        MemoryPatcher::ResetSession();
        MemoryPatcher::g_eboot_address = reinterpret_cast<uintptr_t>(image);
        MemoryPatcher::g_eboot_image_size = size;
        app_version = version;
        validate_range = mapped;
        range_context = context;
        const auto session = setting("BACHATA_MANAGED_PATCH_SESSION");
        if (!session.empty()) {
            const auto config = PatchSession::LoadFromFile(session);
            const auto storage = setting("BACHATA_PATCH_STORAGE");
            if (config.ok && config.config.enabled_patch_ids.empty()) {
                const auto repository = storage / "patches/repository" / config.config.repository_id;
                if (PatchSession::Validate(config.config, repository, title, version) == PatchSession::RejectReason::None)
                    legacy(setting("BACHATA_PATCH_RUNTIME"), title);
                else
                    MemoryPatcher::ApplyManagedSessionFile(session, storage, title, version);
            } else {
                MemoryPatcher::ApplyManagedSessionFile(session, storage, title, version);
            }
        } else {
            legacy(setting("BACHATA_PATCH_RUNTIME"), title);
        }
        const auto builtins = setting("BACHATA_PORT_STABILITY");
        if (stability && !builtins.empty()) {
            const auto profile_version = std::string(stability->version);
            MemoryPatcher::ApplyLegacyPatchesFromXML(builtins / ("stability-" + profile_version + ".xml"));
            const auto* jobs = std::getenv("BACHATA_PORT_JOB_SLEEP");
            if (jobs && std::string_view(jobs) == "1") {
                MemoryPatcher::ApplyLegacyPatchesFromXML(builtins / ("jobs-" + profile_version + ".xml"));
            }
        }
    } catch (const std::exception& failure) {
        std::fprintf(stderr, "PATCH_SESSION_REJECTED reason=%s\n", failure.what());
    }
}
