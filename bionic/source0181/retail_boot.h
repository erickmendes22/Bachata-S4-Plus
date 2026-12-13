// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "core/libraries/playgo/bachata_installed_package.h"
#include <algorithm>
#include <array>
#include <filesystem>
#include <string_view>

namespace BachataBoot {
// Linked boot is independent of installation, PlayGo, and save policy.
constexpr bool LinkedBoot(std::string_view serial) {
    return InstalledPackageTitle(serial) || BachataCompat::IsRetailPort(serial);
}

struct ApplicationModules {
    std::array<const char*,5> pending{};
    unsigned count{};

    void Link(auto& linker, std::string_view serial, const std::filesystem::path& fios,
              bool use_hle, auto& preload, auto&& report) {
        if (!LinkedBoot(serial)) return;
        const auto libc = linker.PrepareBootModule("/app0/sce_module/libc.prx");
        const auto io = use_hle ? -1 : linker.PrepareBootModule(fios);
        if (libc >= 0) {
            auto prepare = [&](const char* file) {
                if (linker.PrepareBootModule(file) >= 0) pending[count++] = file;
            };
            if (BachataCompat::IsDriveclub(serial)) {
                // oskGNMm is intentionally initialized on demand by the game.
                prepare("/app0/libtbb.prx");
                prepare("/app0/libfmod.prx");
                prepare("/app0/libfmodstudio.prx");
                prepare("/app0/iksemelGNMm.prx");
                prepare("/app0/logiWheel.prx");
            } else if (BachataCompat::IsEldenRing(serial)) {
                prepare("/app0/sce_module/libSceNpCppWebApi.prx");
            }
        }
        linker.SelectDonorMspaceProvider(libc);
        linker.SelectDonorBootProviders(libc,io);
        if (libc >= 0 || io >= 0) linker.RelocateAllImports();
        if (libc >= 0) {
            auto a=std::ranges::find(preload,3u), b=std::ranges::find(preload,4u);
            if (a!=preload.end() && b!=preload.end() && a<b) std::iter_swap(a,b);
        }
        report(libc,io);
    }

    void Start(auto& linker, auto&& report) {
        for (unsigned i=0;i<count;++i) {
            int result=0;
            auto handle=linker.LoadAndStartModule(pending[i],0,nullptr,&result);
            report(pending[i],handle,result);
        }
        count=0;
    }
};
}
