// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <array>
#include <cstdint>
#include <mutex>
#include <string_view>
#include "core/libraries/kernel/orbis_error.h"

namespace BachataBoot {
// DRIVECLUB probe.c runtime_start_linked_module and runtime_kernel.c.
// Keep the real FEX handle so sceKernelDlsym can use the same module.
class DriveModules {
    struct Entry {
        std::string_view path;
        int handle{-1};
        int result{};
        bool deferred{}, starting{};
    };
    std::array<Entry,8> modules{};
    std::mutex mutex;

    static std::string_view Name(std::string_view path) {
        return path.substr(path.rfind('/')+1);
    }
public:
    // Registered from literal paths while boot modules are still private.
    void Pin(std::string_view path,int handle,bool deferred=false) {
        if (handle<0) return;
        std::scoped_lock lock{mutex};
        for (auto& entry:modules) {
            if (entry.handle==handle) return;
            if (entry.handle<0) {
                entry={path,handle,0,deferred,!deferred};
                return;
            }
        }
    }

    bool Active() {
        std::scoped_lock lock{mutex};
        return modules.front().handle >= 0;
    }

    void CompleteBoot(int handle,int result) {
        std::scoped_lock lock{mutex};
        for (auto& entry:modules) {
            if (entry.handle==handle && !entry.deferred && entry.starting) {
                entry.result=result;
                entry.starting=false;
                return;
            }
        }
    }

    int Load(const char* path,std::uint64_t args,const void* argp,unsigned flags,
             const void* options,int* out,auto&& initialize) {
        if (!path) return ORBIS_KERNEL_ERROR_EFAULT;
        if (flags || options || (args && !argp)) return ORBIS_KERNEL_ERROR_EINVAL;
        std::unique_lock lock{mutex};
        for (auto& entry:modules) {
            if (entry.handle<0 || Name(entry.path)!=Name(path)) continue;
            if (entry.starting) return ORBIS_KERNEL_ERROR_EBUSY;
            if (entry.deferred) {
                entry.starting=true;
                lock.unlock();
                int result=0;
                const int handle=initialize(entry.path,args,argp,&result);
                lock.lock();
                entry.starting=false;
                if (handle!=entry.handle) return ORBIS_KERNEL_ERROR_ENOENT;
                entry.deferred=false;
                entry.result=result;
            }
            const int result=entry.result;
            const int handle=entry.handle;
            lock.unlock();
            if (out) *out=result;
            return result ? ORBIS_KERNEL_ERROR_ESTART : handle;
        }
        return ORBIS_KERNEL_ERROR_ENOENT;
    }

    int Stop(int handle,std::uint64_t args,const void* argp,unsigned flags,const void* options) {
        if (flags || options || (args && !argp)) return ORBIS_KERNEL_ERROR_EINVAL;
        std::scoped_lock lock{mutex};
        for (const auto& entry:modules)
            if (handle>=0 && entry.handle==handle) return ORBIS_KERNEL_ERROR_EBUSY;
        return ORBIS_KERNEL_ERROR_ESRCH;
    }
};
}
