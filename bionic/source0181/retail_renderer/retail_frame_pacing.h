// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>

namespace Common::RetailFramePacing {

constexpr std::uint32_t FastVblankHz = 480;
constexpr std::chrono::nanoseconds MovieVblankPeriod{1'000'000'000 / 60};
constexpr auto MovieActivityWindow = std::chrono::milliseconds{300};
inline std::atomic<std::uint32_t> limit{};
inline std::atomic<std::int64_t> last_movie_frame{};

inline void Configure(bool enabled, float refresh_hz) {
    last_movie_frame.store(0, std::memory_order_relaxed);
    const auto display_hz = refresh_hz >= 1.0f
                                ? static_cast<std::uint32_t>(std::min(refresh_hz, 120.0f) + 0.5f)
                                : 60;
    limit.store(enabled ? display_hz : 0, std::memory_order_release);
}

inline std::uint32_t FrameLimit() {
    return limit.load(std::memory_order_acquire);
}

template <class TimePoint>
std::int64_t Nanoseconds(TimePoint now) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(now.time_since_epoch()).count();
}

inline void NoteMovieFrame() {
    if (FrameLimit()) {
        last_movie_frame.store(Nanoseconds(std::chrono::steady_clock::now()),
                               std::memory_order_relaxed);
    }
}

template <class TimePoint>
bool MovieActive(TimePoint now) {
    const auto last = last_movie_frame.load(std::memory_order_relaxed);
    return last != 0 && Nanoseconds(now) - last < MovieActivityWindow.count() * 1'000'000;
}

template <class TimePoint>
TimePoint NextFlip(TimePoint slot, TimePoint now, std::chrono::nanoseconds period) {
    // The Daedalus window limits both catch-up and accumulated delay.
    return std::clamp(slot + period, now + period - period / 16, now + period);
}

} // namespace Common::RetailFramePacing
