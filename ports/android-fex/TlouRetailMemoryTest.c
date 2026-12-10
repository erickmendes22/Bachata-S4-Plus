// SPDX-License-Identifier: GPL-2.0-or-later
// Reproduce the boot allocations from diagnostic 9B2346EE in the port's allocator.
#include "runtime_memory.c"
#include <assert.h>

static int32_t test_errno;
int32_t *runtime_errno(void) { return &test_errno; }
uintptr_t runtime_lookup(const RuntimeExport *table, size_t count, const char *name) {
    (void)table;
    (void)count;
    (void)name;
    return 0;
}

int main(void) {
    const uint64_t mib = UINT64_C(1) << 20;
    assert(unsetenv("GOW3_DMEM_MB") == 0);
    assert(direct_size() == 4608 * mib);
    assert(POOL_SIZE == 5056 * mib);
    int64_t offset = -1;
    assert(direct_allocate(0, direct_size(), UINT64_C(0xa1c00000), 2 * mib, 3, &offset) == 0);
    assert(offset == 0);
    assert(direct_allocate(0, direct_size(), UINT64_C(0x7d000000), 2 * mib, 0, &offset) == 0);
    assert(offset == UINT64_C(0xa1c00000));
    assert(unsetenv("GOW3_DMEM_REPORT_MB") == 0);
    assert(direct_size() == 5056 * mib);
    assert(direct_allocate(0, direct_size(), 768 * mib, 2 * mib, 0, &offset) == NO_SPACE);
    puts("TLOU retail startup fits both arenas and keeps the port's full backing pool");
}
