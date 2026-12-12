// SPDX-License-Identifier: GPL-2.0-or-later
// Constant ring shared by the Elden Ring and Spider-Man Android ports. The FEX recorder owns allocations and
// stamps each completed draw. Epochs retain immutable copies until GPU retirement.

#pragma once

#include <algorithm>
#include <array>
#include <cstring>
#include <span>

#include <cstdlib>
#include <deque>
#include <optional>

#include <xxhash.h>

#include "common/assert.h"
#include "common/types.h"
#include "video_core/buffer_cache/buffer.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"

namespace Vulkan {

class ConstantRing {
public:
    static constexpr u64 Capacity = 32ull << 20;
    static constexpr u64 EpochBytes = 8ull << 20;

    ConstantRing(const Instance& instance, Scheduler& scheduler_)
        : scheduler{scheduler_}, atom_size{instance.NonCoherentAtomSize()},
          buffer{instance, 0, Capacity, RingMemoryType(), "Daedalus constant ring"} {
        ASSERT(!buffer.mapped_data.empty());
    }

    [[nodiscard]] const VideoCore::Buffer& Buffer() const noexcept {
        return buffer;
    }

    /// Hash and upload the same FEX snapshot. A collision can only add a copy.
    std::optional<u64> Copy(VAddr address, std::span<const u8> bytes, u64 alignment) {
        const u64 size = bytes.size();
        alignment = std::max(alignment, atom_size);
        if (!size || size > Capacity || !alignment ||
            (alignment & (alignment - 1)) != 0 || alignment > Capacity) {
            return std::nullopt;
        }
        const u64 key = (address ^ (size << 40)) * 0x9E3779B97F4A7C15ull;
        auto& entry = copies[key >> (64 - 13)];
        const u64 hash = address ? XXH3_64bits(bytes.data(), size) : 0;
        if (address && entry.address == address && entry.size == size && entry.hash == hash &&
            entry.position >= epoch_start && entry.offset % alignment == 0 &&
            std::memcmp(buffer.mapped_data.data() + entry.offset, bytes.data(), size) == 0) {
            return entry.offset;
        }
        const auto offset = Allocate(size, alignment);
        if (!offset) {
            return std::nullopt;
        }
        std::memcpy(buffer.mapped_data.data() + *offset, bytes.data(), size);
        buffer.Flush(*offset, size);
        if (address) {
            entry = {address, hash, position - size, *offset, size};
        }
        return offset;
    }

    // Once a new epoch starts, later commands can no longer deduplicate against the
    // previous one. Its final recording tick is sufficient to retire all its bytes.
    void NextEpochIfFull() {
        if (position - epoch_start >= EpochBytes) {
            sealed_epochs.push_back({position, last_use_tick});
            epoch_start = position;
        }
    }

    void Stamp() {
        last_use_tick = scheduler.CurrentTick();
    }

private:
    // Cached host memory is opt-in, matching BB_RING_CACHED on the Android port.
    static VideoCore::MemoryType RingMemoryType() {
        const char* env = std::getenv("BB_RING_CACHED");
        return env && env[0] == '1' ? VideoCore::MemoryType::HostCached
                                    : VideoCore::MemoryType::Stream;
    }

    std::optional<u64> Allocate(u64 size, u64 alignment) {
        u64 at = (position + alignment - 1) & ~(alignment - 1);
        if (at % Capacity + size > Capacity) {
            at += Capacity - at % Capacity;
        }
        const u64 end = at + size;
        if (end - retired > Capacity) {
            Retire();
            if (end - retired > Capacity) {
                return std::nullopt;
            }
        }
        position = end;
        return at % Capacity;
    }

    void Retire() {
        auto* semaphore = scheduler.GetWorkSemaphore();
        semaphore->Refresh();
        while (!sealed_epochs.empty() && semaphore->IsFree(sealed_epochs.front().tick)) {
            retired = sealed_epochs.front().end;
            sealed_epochs.pop_front();
        }
    }

    struct CopyEntry {
        VAddr address{};
        u64 hash{}, position{}, offset{}, size{};
    };
    struct Epoch {
        u64 end;
        u64 tick;
    };

    Scheduler& scheduler;
    const u64 atom_size;
    VideoCore::Buffer buffer;
    std::array<CopyEntry, 8192> copies{};
    std::deque<Epoch> sealed_epochs;
    u64 position{};
    u64 retired{};
    u64 epoch_start{};
    u64 last_use_tick{};
};

} // namespace Vulkan
