// SPDX-License-Identifier: GPL-2.0-or-later
// The port owns controller input. This adapter connects its file transport
// to the control socket expected by the Bachata Android frontend.
#include <jni.h>
#include <cstdio>
#include <fstream>
#include <memory>
#include <sstream>
#include <string>
#include <utility>
#include <sys/socket.h>
#include <sys/time.h>
#include "platform/bachata/runtime_client.h"

namespace {
using Platform::Bachata::ControllerSnapshot;
using Platform::Bachata::RuntimeClient;

std::string utf8(JNIEnv* env, jstring text) {
    const char* chars = env->GetStringUTFChars(text, nullptr);
    if (!chars) return {};
    std::string value(chars);
    env->ReleaseStringUTFChars(text, chars);
    return value;
}

std::string pad_tokens(const ControllerSnapshot& snapshot) {
    constexpr std::pair<unsigned, const char*> buttons[] = {
        {0x2, "l3"}, {0x4, "r3"}, {0x8, "options"}, {0x10, "up"},
        {0x20, "right"}, {0x40, "down"}, {0x80, "left"}, {0x100, "l2"},
        {0x200, "r2"}, {0x400, "l1"}, {0x800, "r1"}, {0x1000, "triangle"},
        {0x2000, "circle"}, {0x4000, "cross"}, {0x8000, "square"},
    };
    std::ostringstream stream;
    for (const auto& [flag, token] : buttons) {
        if (snapshot.buttons & flag) stream << token << ' ';
    }
    if (snapshot.buttons & 0x100000) {
        stream << (snapshot.touch_down && snapshot.touch_x >= 960 ? "touchpad_right " : "touchpad_left ");
    }
    stream << "lx=" << snapshot.left_x << " ly=" << snapshot.left_y
           << " rx=" << snapshot.right_x << " ry=" << snapshot.right_y
           << " l2=" << snapshot.left_trigger << " r2=" << snapshot.right_trigger << '\n';
    return stream.str();
}

void write_pad(const std::string& path, const ControllerSnapshot& snapshot) {
    if (snapshot.slot != 0) return; // The port exposes one local guest pad.
    const auto temporary = path + ".next";
    std::ofstream script(temporary);
    script << pad_tokens(snapshot);
    script.close();
    if (script) std::rename(temporary.c_str(), path.c_str());
}
} // namespace

extern "C" JNIEXPORT jlong JNICALL
Java_ro_cobrabm_fexdroid_TlouPortSession_connectControl(
    JNIEnv* env, jclass, jstring socket, jstring pad) {
    const auto path = utf8(env, socket);
    const auto input = utf8(env, pad);
    if (env->ExceptionCheck() || path.empty() || input.empty()) return 0;
    auto connection = RuntimeClient::Connect(path);
    if (!connection) return 0;
    const timeval timeout{0, 250000};
    if (setsockopt(connection->NativeHandleForTest(), SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) != 0)
        return 0;
    auto control = std::make_unique<RuntimeClient>(std::move(*connection));
    if (!control->SendHello() || !control->SendStarting() ||
        !control->StartInputReader([input](const ControllerSnapshot& snapshot) {
            write_pad(input, snapshot);
        })) return 0;
    return reinterpret_cast<jlong>(control.release());
}

extern "C" JNIEXPORT void JNICALL
Java_ro_cobrabm_fexdroid_TlouPortSession_reportFrames(
    JNIEnv*, jclass, jlong opaque, jboolean first, jlong frames) {
    auto* control = reinterpret_cast<RuntimeClient*>(opaque);
    if (first && !control->SendRunning()) return;
    for (jlong frame = 0; frame < frames; ++frame) {
        if (!control->SendFramePresented()) return;
    }
}

extern "C" JNIEXPORT void JNICALL
Java_ro_cobrabm_fexdroid_TlouPortSession_disconnectControl(
    JNIEnv*, jclass, jlong opaque, jint exit_code) {
    std::unique_ptr<RuntimeClient> control(reinterpret_cast<RuntimeClient*>(opaque));
    control->SendStopped(exit_code);
}
