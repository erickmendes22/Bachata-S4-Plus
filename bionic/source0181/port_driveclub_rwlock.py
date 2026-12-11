"""Use the DRIVECLUB Port's reader ownership and recursive read semantics."""
from pathlib import Path


def apply(root: Path) -> None:
    threads = root / "src/core/libraries/kernel/threads"
    (threads / "driveclub_rwlock.h").write_text(OWNER_REGISTRY)
    target = threads / "rwlock.cpp"
    source = target.read_text()
    include = '#include "common/elf_info.h"'
    source = source.replace(include, '#include "common/bachata_title_ids.h"\n' + include +
        '\n#include "core/libraries/kernel/threads/driveclub_rwlock.h"')
    mark = "static s32 sdk_version;"
    source = source.replace(mark, mark + """

static DriveclubRwlocks<PthreadRwlockT> driveclub_locks;

static bool UsesDriveclubRwlocks() {
    return BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial());
}

static int DriveclubAcquire(PthreadRwlockT* lock, bool write, bool attempt,
                            const OrbisKernelTimespec* time = nullptr) {
    auto result = driveclub_locks.Acquire(lock, write, attempt);
    if (result != POSIX_EBUSY || !time) return result;
    if (time->tv_nsec < 0 || time->tv_nsec >= 1000000000) return POSIX_EINVAL;
    return driveclub_locks.Acquire(lock, write, false, time->TimePoint());
}
""")
    # Absolute timed calls must try once before checking the timeout, as in the Port.
    calls = {
        "init": "driveclub_locks.Init(rwlock)",
        "destroy": "driveclub_locks.Destroy(rwlock)",
        "unlock": "driveclub_locks.Unlock(rwlock)",
        "rdlock": "DriveclubAcquire(rwlock, false, false)",
        "wrlock": "DriveclubAcquire(rwlock, true, false)",
        "tryrdlock": "DriveclubAcquire(rwlock, false, true)",
        "trywrlock": "DriveclubAcquire(rwlock, true, true)",
        "timedrdlock": "DriveclubAcquire(rwlock, false, abstime != nullptr, abstime)",
        "timedwrlock": "DriveclubAcquire(rwlock, true, abstime != nullptr, abstime)",
    }
    for suffix in ("rdlock", "wrlock"):
        write = "true" if suffix == "wrlock" else "false"
        signature = f"posix_pthread_rwlock_reltimed{suffix}_np(PthreadRwlockT* rwlock, u32 usec) {{"
        if source.count(signature) != 1:
            raise ValueError(f"DRIVECLUB relative lock anchor changed: {suffix}")
        source = source.replace(signature, signature + f"""
    if (UsesDriveclubRwlocks()) {{
        const auto deadline = AbsTimeAfter(usec);
        return DriveclubAcquire(rwlock, {write}, true, &deadline);
    }}""")
    for name, call in calls.items():
        signature = f"int PS4_SYSV_ABI posix_pthread_rwlock_{name}("
        if source.count(signature) != 1:
            raise ValueError(f"DRIVECLUB lock anchor changed: {name}")
        start = source.index("{", source.index(signature)) + 1
        source = source[:start] + f"\n    if (UsesDriveclubRwlocks()) return {call};" + source[start:]
    target.write_text(source)


OWNER_REGISTRY = r'''// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <chrono>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>
#include <unordered_map>

#include "core/libraries/kernel/posix_error.h"

namespace Libraries::Kernel {

// Adapted from runtime_rwlock.c in the DRIVECLUB Port. A queued writer
// does not block recursive readers. Handle validation and ownership are
// performed before touching host state, also for an unlock after a failed try.
template<class Handle>
class DriveclubRwlocks {
    struct State {
        std::condition_variable changed;
        std::unordered_map<std::thread::id, unsigned> readers;
        std::thread::id writer;
        unsigned waiting{};
    };

    std::mutex mutex;
    std::unordered_map<Handle, std::unique_ptr<State>> locks;

    int Create(Handle* slot) {
        try {
            auto state = std::make_unique<State>();
            const auto handle = reinterpret_cast<Handle>(state.get());
            locks.emplace(handle, std::move(state));
            *slot = handle;
            return 0;
        } catch (const std::bad_alloc&) {
            return POSIX_ENOMEM;
        }
    }

public:
    int Init(Handle* slot) {
        if (!slot) return POSIX_EINVAL;
        std::scoped_lock guard{mutex};
        return Create(slot);
    }

    int Destroy(Handle* slot) {
        if (!slot) return POSIX_EINVAL;
        std::scoped_lock guard{mutex};
        if (!*slot) return 0;
        auto found = locks.find(*slot);
        if (found == locks.end()) return POSIX_EINVAL;
        const auto& state = *found->second;
        if (state.waiting || state.writer != std::thread::id{} || !state.readers.empty())
            return POSIX_EBUSY;
        locks.erase(found);
        *slot = reinterpret_cast<Handle>(1);
        return 0;
    }

    int Acquire(Handle* slot, bool write, bool attempt,
                std::optional<std::chrono::system_clock::time_point> deadline = {}) {
        if (!slot) return POSIX_EINVAL;
        std::unique_lock guard{mutex};
        if (!*slot) {
            if (const int result = Create(slot)) return result;
        }
        auto found = locks.find(*slot);
        if (found == locks.end()) return POSIX_EINVAL;
        auto& state = *found->second;
        const auto owner = std::this_thread::get_id();
        if (state.writer == owner || (write && state.readers.contains(owner))) {
            return attempt ? POSIX_EBUSY : POSIX_EDEADLK;
        }
        const auto ready = [&] {
            return state.writer == std::thread::id{} && (!write || state.readers.empty());
        };
        if (!ready()) {
            if (attempt) return POSIX_EBUSY;
            ++state.waiting;
            bool acquired = true;
            if (deadline) acquired = state.changed.wait_until(guard, *deadline, ready);
            else state.changed.wait(guard, ready);
            --state.waiting;
            if (!acquired) return POSIX_ETIMEDOUT;
        }
        if (write) state.writer = owner;
        else {
            try {
                ++state.readers[owner];
            } catch (const std::bad_alloc&) {
                return POSIX_ENOMEM;
            }
        }
        return 0;
    }

    int Unlock(Handle* slot) {
        if (!slot) return POSIX_EINVAL;
        std::scoped_lock guard{mutex};
        auto found = locks.find(*slot);
        if (found == locks.end()) return POSIX_EINVAL;
        auto& state = *found->second;
        const auto owner = std::this_thread::get_id();
        if (state.writer == owner) {
            state.writer = {};
        } else {
            auto reader = state.readers.find(owner);
            if (reader == state.readers.end()) return POSIX_EPERM;
            if (--reader->second == 0) state.readers.erase(reader);
        }
        if (state.readers.empty()) state.changed.notify_all();
        return 0;
    }
};

} // namespace Libraries::Kernel
'''
