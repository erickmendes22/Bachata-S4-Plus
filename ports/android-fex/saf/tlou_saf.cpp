// SPDX-License-Identifier: GPL-2.0-or-later
#include "tlou_saf.h"
#include "android_saf_bridge.h"
#include "android_saf_companion.h"
#include "android_saf_transport.h"
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <optional>
#include <strings.h>
#include <string>
#include <string_view>
#include <unordered_set>
#include <utility>
#include <vector>
#include <unistd.h>

namespace {
struct Path {
    std::string name;
    bool companion;
    bool resource_root;
};

struct FileInfo {
    std::string path;
    bool companion;
    bool directory;
    unsigned long long size;
    long long modified;
};

std::vector<Path> roots;
std::atomic<unsigned> missing_archives{0};

std::optional<std::string> relative_path(std::string_view requested) {
    if (requested == "/hostapp" || requested.starts_with("/hostapp/"))
        requested.remove_prefix(8);
    else if (requested == "/app0" || requested.starts_with("/app0/"))
        requested.remove_prefix(5);
    else if (requested.starts_with('/'))
        return std::nullopt;
    std::string result;
    while (!requested.empty()) {
        const auto slash = requested.find('/');
        const auto part = requested.substr(0, slash);
        if (part == ".." || part.find('\\') != part.npos) return std::nullopt;
        if (!part.empty() && part != ".") {
            result += '/';
            result += part;
        }
        if (slash == requested.npos) break;
        requested.remove_prefix(slash + 1);
    }
    return result;
}

bool stat(FileInfo& file) {
    const auto query = file.companion ? BachataCompanionSaf::StatPath : BachataSaf::StatPath;
    return query(file.path, &file.directory, &file.size, &file.modified);
}

std::string folded(std::string name) {
    for (char& c : name) if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
    return name;
}

bool content_path(const std::string& value) {
    const auto path = folded(value);
    return path.empty() || path == "/build" || path.starts_with("/build/") ||
           path == "/data" || path.starts_with("/data/") ||
           (path.find('/', 1) == path.npos && path.ends_with(".psarc"));
}

std::optional<FileInfo> locate(const std::string& relative) {
    for (const auto& root : roots) {
        if (root.resource_root && !content_path(relative)) continue;
        FileInfo result{root.name + relative, root.companion, false, 0, 0};
        if (stat(result)) return result;
    }
    return std::nullopt;
}

std::optional<int> open_file(const FileInfo& file) {
    return file.companion ? BachataCompanionSaf::OpenFd(file.path) : BachataSaf::OpenFd(file.path);
}

void add_roots(bool companion, bool resources) {
    for (const std::string_view layout : {"/app0", "/app0/app0", "/app0/Image0"}) {
        std::string path(layout);
        if (resources) path += "/dvdroot_ps4";
        FileInfo directory{path, companion, false, 0, 0};
        if (!stat(directory) || !directory.directory) continue;
        std::printf("TLOU_ASSETS layer=%s root=%s\n", companion ? "companion" : "selected", path.c_str());
        roots.push_back({std::move(path), companion, resources});
    }
}

template <typename Entry, typename List>
bool list_entries(List list, const Path& root, const std::string& path, std::unordered_set<std::string>& seen,
                  tlou_saf_entry callback, void* user) {
    std::vector<Entry> entries;
    if (!list(path, entries)) return false;
    for (const auto& entry : entries) {
        if (root.resource_root && path == root.name && !content_path("/" + entry.name)) continue;
        if (seen.insert(folded(entry.name)).second) callback(user, entry.name.c_str(), entry.directory);
    }
    return true;
}

void log_archives() {
    using BachataSaf::Protocol::Read32;
    for (const char* name : {"/patch.psarc", "/build/ps4/main/common.psarc",
                            "/build/ps4/main/sp-common.psarc", "/build/ps4/main/gallery1.psarc"}) {
        auto file = locate(name);
        const char* outcome = "absent";
        if (file && !file->directory) {
            outcome = "unreadable";
            if (auto fd = open_file(*file)) {
                std::array<std::uint8_t, 32> header{};
                ssize_t read_bytes;
                do { read_bytes = pread(*fd, header.data(), header.size(), 0); }
                while (read_bytes < 0 && errno == EINTR);
                close(*fd);
                if (read_bytes >= 0) {
                    const auto toc = static_cast<unsigned long long>(Read32(header.data() + 12));
                    const auto entry_size = Read32(header.data() + 16);
                    const auto entries = Read32(header.data() + 20);
                    const auto block = Read32(header.data() + 24);
                    // Mirror the port's optional PSARC check against the provider descriptor.
                    const bool valid = read_bytes == static_cast<ssize_t>(header.size()) &&
                        Read32(header.data()) == 0x50534152 &&
                        entry_size >= 30 && entry_size <= 256 && entries && entries <= 1000000 &&
                        block && block <= 16 * 1024 * 1024 &&
                        toc >= 32 + static_cast<unsigned long long>(entry_size) * entries && toc <= file->size;
                    outcome = valid ? "ready" : "invalid-header";
                }
            }
        }
        std::printf("TLOU_ASSETS archive=%s status=%s source=%s\n", name, outcome,
                    file ? file->path.c_str() : "-");
    }
}
}

void tlou_saf_shutdown() {
    roots.clear();
    BachataSaf::Shutdown();
    BachataCompanionSaf::Shutdown();
}

bool tlou_saf_configure(const std::string& socket, const std::string& token, const std::string& hint,
                        const std::string& work, const std::string& otherSocket,
                        const std::string& otherToken, bool otherIsUpdate) {
    tlou_saf_shutdown();
    if (!BachataSaf::Configure(socket, token, hint, work)) return false;
    const bool paired = !otherSocket.empty();
    if (paired && !BachataCompanionSaf::Configure(otherSocket, otherToken, hint, work)) return false;
    // The physical app0/build entries take priority over the DVD alias, just as
    // TlouApp0Assets does. Within each layout the update is the upper layer.
    for (const bool nested : {false, true}) {
        if (paired && otherIsUpdate) add_roots(true, nested);
        add_roots(false, nested);
        if (paired && !otherIsUpdate) add_roots(true, nested);
    }
    return !roots.empty();
}

int tlou_saf_configure_from_env() {
    const auto value = [](const char* name) {
        const auto* item = std::getenv(name);
        return item ? item : "";
    };
    const std::string socket = value("BACHATA_PORT_SAF_SOCKET");
    const std::string token = value("BACHATA_PORT_SAF_TOKEN");
    if (socket.empty() && token.empty()) return 0;
    if (!tlou_saf_configure(socket, token, value("BACHATA_PORT_SAF_ROOT"), value("TMPDIR"),
                            value("BACHATA_PORT_SAF_OTHER_SOCKET"), value("BACHATA_PORT_SAF_OTHER_TOKEN"),
                            std::string_view(value("BACHATA_PORT_SAF_OTHER_UPDATE")) == "1")) return -EIO;
    log_archives();
    return 0;
}

int tlou_saf_enabled() { return !roots.empty(); }

int tlou_saf_open(const char* requested) {
    const auto relative = relative_path(requested);
    if (!relative) return -EACCES;
    const auto file = locate(*relative);
    if (!file) return -ENOENT;
    if (file->directory) return -EISDIR;
    if (const auto fd = open_file(*file)) return *fd;
    return -EIO;
}

int tlou_saf_stat(const char* requested, struct stat* result) {
    const auto relative = relative_path(requested);
    if (!relative) return -EACCES;
    const auto file = locate(*relative);
    if (!file) {
        if (relative->ends_with(".psarc") && missing_archives.fetch_add(1, std::memory_order_relaxed) < 24)
            std::fprintf(stderr, "TLOU_ASSETS missing-request=%s\n", requested);
        return -ENOENT;
    }
    *result = {};
    result->st_mode = file->directory ? (S_IFDIR | 0555) : (S_IFREG | 0444);
    result->st_nlink = 1;
    result->st_size = static_cast<off_t>(file->size);
    result->st_blksize = 4096;
    result->st_blocks = static_cast<blkcnt_t>(file->size / 512 + (file->size % 512 != 0));
    result->st_mtim.tv_sec = file->modified / 1000;
    result->st_mtim.tv_nsec = (file->modified % 1000) * 1000000;
    return 0;
}

int tlou_saf_list(const char* requested, tlou_saf_entry callback, void* user) {
    const auto relative = relative_path(requested);
    if (!relative) return -EACCES;
    const auto file = locate(*relative);
    if (!file) return -ENOENT;
    if (!file->directory) return -ENOTDIR;
    callback(user, ".", 1);
    callback(user, "..", 1);
    std::unordered_set<std::string> seen{".", ".."};
    for (const auto& root : roots) {
        if (root.resource_root && !content_path(*relative)) continue;
        const std::string path = root.name + *relative;
        if (root.companion)
            list_entries<BachataCompanionSaf::Entry>(BachataCompanionSaf::List, root, path, seen, callback, user);
        else
            list_entries<BachataSaf::Entry>(BachataSaf::List, root, path, seen, callback, user);
    }
    return 0;
}
