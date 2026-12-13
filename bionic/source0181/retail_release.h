// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>
#if defined(__linux__)
#include <sys/mman.h>
#include <unistd.h>
#endif

namespace BachataDmem {
// The shadPS4 backing view is MAP_SHARED over BackingDmem. MADV_REMOVE
// punches out the corresponding memfd pages without exposing its private fd.
// Never round outwards. Only the actual physical owner can discard storage.
inline bool ReleaseBytes(void* bytes, std::size_t length) {
    if (!length) return true;
#if defined(__linux__) && defined(MADV_REMOVE)
    static const auto page=sysconf(_SC_PAGESIZE);
    if (page>0 && reinterpret_cast<std::uintptr_t>(bytes)%page==0 && length%page==0 &&
        madvise(bytes,length,MADV_REMOVE)==0) return true;
#endif
    std::memset(bytes,0,length);
    return false;
}
}
