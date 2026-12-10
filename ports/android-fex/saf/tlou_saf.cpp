// SPDX-License-Identifier: GPL-2.0-or-later
#include "tlou_saf.h"
#include "android_saf_bridge.h"
#include <algorithm>
#include <cerrno>
#include <cstdlib>
#include <strings.h>
#include <string>
#include <string_view>
#include <vector>

namespace {
std::string guest_path(std::string_view requested) {
    if (requested.starts_with("/hostapp") &&
        (requested.size() == 8 || requested[8] == '/'))
        requested.remove_prefix(8);
    else if (requested.starts_with("/app0") &&
             (requested.size() == 5 || requested[5] == '/'))
        requested.remove_prefix(5);
    else if (requested.starts_with('/'))
        return {};
    std::string result = "/app0";
    while (!requested.empty()) {
        const auto slash = requested.find('/');
        const auto part = requested.substr(0, slash);
        if (part == ".." || part.find('\\') != part.npos) return {};
        if (!part.empty() && part != ".") {
            result += '/';
            result += part;
        }
        if (slash == requested.npos) break;
        requested.remove_prefix(slash + 1);
    }
    return result;
}

std::string nested_build(const std::string& path) {
    constexpr std::string_view prefix = "/app0/build";
    if (path == prefix || (path.starts_with(prefix) && path[prefix.size()] == '/'))
        return "/app0/dvdroot_ps4" + path.substr(5);
    return {};
}

bool stat_path(const std::string& path, bool* directory, unsigned long long* size, long long* modified) {
    if (BachataSaf::StatPath(path, directory, size, modified)) return true;
    const auto nested = nested_build(path);
    return !nested.empty() && BachataSaf::StatPath(nested, directory, size, modified);
}
}

int tlou_saf_configure_from_env() {
    const auto* socket = std::getenv("BACHATA_PORT_SAF_SOCKET");
    const auto* token = std::getenv("BACHATA_PORT_SAF_TOKEN");
    if (!socket && !token) return 0;
    const auto* hint = std::getenv("BACHATA_PORT_SAF_ROOT");
    const auto* work = std::getenv("TMPDIR");
    if (!socket || !token || !hint || !work ||
        !BachataSaf::Configure(socket, token, hint, work)) return -EIO;
    return 0;
}

int tlou_saf_enabled() { return BachataSaf::Enabled(); }

int tlou_saf_open(const char* requested) {
    const auto path = guest_path(requested);
    if (path.empty()) return -EACCES;
    if (auto fd = BachataSaf::OpenFd(path)) return *fd;
    // Merge dvdroot_ps4/build the same way the port builds its local app0 view.
    // An existing direct entry still takes priority, even if opening it fails.
    const auto nested = nested_build(path);
    if (!nested.empty() && !BachataSaf::StatPath(path))
        if (auto fd = BachataSaf::OpenFd(nested)) return *fd;
    return -ENOENT;
}

int tlou_saf_stat(const char* requested, struct stat* result) {
    const auto path = guest_path(requested);
    if (path.empty()) return -EACCES;
    bool directory = false;
    unsigned long long size = 0;
    long long modified = 0;
    if (!stat_path(path, &directory, &size, &modified)) return -ENOENT;
    *result = {};
    result->st_mode = directory ? (S_IFDIR | 0555) : (S_IFREG | 0444);
    result->st_nlink = 1;
    result->st_size = static_cast<off_t>(size);
    result->st_blksize = 4096;
    result->st_blocks = static_cast<blkcnt_t>(size / 512 + (size % 512 != 0));
    result->st_mtim.tv_sec = modified / 1000;
    result->st_mtim.tv_nsec = (modified % 1000) * 1000000;
    return 0;
}

int tlou_saf_list(const char* requested, tlou_saf_entry callback, void* user) {
    const auto path = guest_path(requested);
    if (path.empty()) return -EACCES;
    std::vector<BachataSaf::Entry> direct, nested;
    const bool have_direct = BachataSaf::List(path, direct);
    const auto alias = nested_build(path);
    const bool have_nested = !alias.empty() && BachataSaf::List(alias, nested);
    if (!have_direct && !have_nested) return -ENOENT;
    if (!have_direct) direct.clear();
    if (!have_nested) nested.clear();
    callback(user, ".", 1);
    callback(user, "..", 1);
    for (const auto& entry : direct) callback(user, entry.name.c_str(), entry.directory);
    // Compare the immediate children using the same case rules as the broker.
    std::sort(direct.begin(), direct.end(), [](const auto& a, const auto& b) {
        return strcasecmp(a.name.c_str(), b.name.c_str()) < 0;
    });
    for (const auto& entry : nested) {
        const auto match = std::lower_bound(direct.begin(), direct.end(), entry.name,
            [](const auto& prior, const std::string& name) {
                return strcasecmp(prior.name.c_str(), name.c_str()) < 0;
            });
        if (match == direct.end() || strcasecmp(match->name.c_str(), entry.name.c_str()) != 0)
            callback(user, entry.name.c_str(), entry.directory);
    }
    return 0;
}
