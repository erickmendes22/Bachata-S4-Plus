// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <sys/stat.h>
#ifdef __cplusplus
#include <string>
void tlou_saf_shutdown();
bool tlou_saf_configure(const std::string& socket, const std::string& token, const std::string& hint,
                        const std::string& work, const std::string& otherSocket,
                        const std::string& otherToken, bool otherIsUpdate);
extern "C" {
#endif
typedef void (*tlou_saf_entry)(void*, const char*, int);
int tlou_saf_configure_from_env(void);
int tlou_saf_base_ready(void);
int tlou_saf_enabled(void);
int tlou_saf_open(const char* path);
int tlou_saf_stat(const char* path, struct stat* result);
int tlou_saf_list(const char* path, tlou_saf_entry callback, void* user);
#ifdef __cplusplus
}
#endif
