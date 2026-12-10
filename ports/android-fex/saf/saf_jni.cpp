// SPDX-License-Identifier: GPL-2.0-or-later
#include <jni.h>
#include "android_saf_bridge.h"
#include <array>
#include <cerrno>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <string>
#include <string_view>
#include <utility>
#include <unistd.h>

namespace {
std::string utf8(JNIEnv* env, jstring text) {
    const char* chars = env->GetStringUTFChars(text, nullptr);
    if (!chars) return {};
    std::string value(chars);
    env->ReleaseStringUTFChars(text, chars);
    return value;
}

bool copy_boot_file(std::string_view relative, const std::filesystem::path& dest, std::uint64_t limit) {
    const auto fd = BachataSaf::OpenFd("/app0/" + std::string(relative));
    if (!fd) return false;
    std::ofstream output(dest, std::ios::binary);
    std::array<char, 65536> buffer;
    std::uint64_t bytes = 0;
    bool ok = false;
    while (output) {
        const auto n = read(*fd, buffer.data(), buffer.size());
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || static_cast<std::uint64_t>(n) > limit - bytes) break;
        if (n == 0) {
            ok = bytes != 0;
            break;
        }
        bytes += n;
        output.write(buffer.data(), n);
    }
    close(*fd);
    output.close();
    return ok && output.good();
}
}

extern "C" JNIEXPORT jstring JNICALL
Java_ro_cobrabm_fexdroid_TlouPortSession_stageSafBoot(
    JNIEnv* env, jclass, jstring socket, jstring token, jstring hint, jstring output) {
    const std::filesystem::path dest = utf8(env, output);
    const auto socket_name = utf8(env, socket);
    const auto auth = utf8(env, token);
    const auto game = utf8(env, hint);
    if (env->ExceptionCheck()) return nullptr;
    struct Shutdown { ~Shutdown() { BachataSaf::Shutdown(); } } close_session;
    if (!BachataSaf::Configure(socket_name, auth, game, dest.parent_path())) {
        return env->NewStringUTF("Não foi possível abrir a pasta de jogo autorizada no Bachata.");
    }
    constexpr std::pair<std::string_view, std::uint64_t> required[] = {
        {"sce_sys/param.sfo", 1ULL << 20},
        {"sce_module/libc.prx", 128ULL << 20},
        {"sce_module/libSceFios2.prx", 128ULL << 20},
        {"eboot.bin", 512ULL << 20},
    };
    for (const auto& [name, limit] : required) {
        const auto target = dest / name;
        std::error_code error;
        std::filesystem::create_directories(target.parent_path(), error);
        if (error || !copy_boot_file(name, target, limit)) {
            const auto message = "Falha ao ler pela pasta autorizada: " + std::string(name);
            return env->NewStringUTF(message.c_str());
        }
    }
    return nullptr;
}
