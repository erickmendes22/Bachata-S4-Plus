// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <array>
#include <cstdint>
#include <mutex>

namespace BachataCompat {
class DrivePad {
    struct Slot {
        int user, type, index;
        bool extended, used;
    };
    std::array<Slot,16> slots{};
    std::mutex mutex;
    bool ready{};
    bool ValidLocked(int id) const {
        return id > 0 && id <= int(slots.size()) && slots[id-1].used;
    }
public:
    static constexpr int BadArg = int32_t(0x80920001u), BadHandle = int32_t(0x80920003u);
    void Init() { std::lock_guard guard(mutex); ready = true; }
    int Open(int user, int type, int index, bool extended, bool lookup = false) {
        std::lock_guard guard(mutex);
        if (!ready) return int32_t(0x80920005u);
        if (extended && type == 1) type = 0;
        if (user < 0 || type == 1) return BadArg;
        int free = -1;
        for (int i = 0; i < int(slots.size()); ++i) {
            const auto& s = slots[i];
            if (!s.used) {
                if (free < 0) free = i;
            } else if (s.user == user && s.type == type && s.index == index && s.extended == extended) {
                return lookup ? i + 1 : int32_t(0x80920004u);
            }
        }
        if (lookup) return BadHandle;
        if (free < 0) return int32_t(0x80920007u);
        slots[free] = {user, type, index, extended, true};
        return free + 1;
    }
    bool Valid(int id) {
        std::lock_guard guard(mutex);
        return ValidLocked(id);
    }
    int Close(int id) {
        std::lock_guard guard(mutex);
        if (!ValidLocked(id)) return BadHandle;
        slots[id-1].used = false;
        return 0;
    }
};
}
