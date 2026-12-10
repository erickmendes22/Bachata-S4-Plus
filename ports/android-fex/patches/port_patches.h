// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
typedef int (*BachataPatchMapped)(void* context, uint64_t offset, uint64_t size);
void bachata_apply_port_patches(void* image, uint64_t size, const char* app0,
                               BachataPatchMapped mapped, void* context);
#ifdef __cplusplus
}
#endif
