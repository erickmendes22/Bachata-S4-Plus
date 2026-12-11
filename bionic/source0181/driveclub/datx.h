// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <limits>
#include <iterator>
#include <span>
#include <vector>
#include <openssl/evp.h>
#include "core/file_sys/ifile.h"

namespace Core::FileSys::DriveclubArchive {

inline constexpr size_t MaxPackSize = 64 * 1024 * 1024;

inline u32 Read32(const u8* p) {
    return u32(p[0]) | u32(p[1]) << 8 | u32(p[2]) << 16 | u32(p[3]) << 24;
}

inline u64 Read64(const u8* p) {
    return Read32(p) | u64(Read32(p + 4)) << 32;
}

inline char CanonicalCharacter(unsigned char c) {
    if (c >= 'a' && c <= 'z') return c - ('a' - 'A');
    return c == '\\' ? '/' : c;
}

inline std::string CanonicalName(std::string_view name) {
    std::string result;
    result.reserve(name.size());
    std::ranges::transform(name, std::back_inserter(result), CanonicalCharacter);
    return result;
}

// DriveClub Recomp Android's DatxQualityIndex and ArchiveQuality.
// The DATX name hash wraps at 32 bits, and the compressed names disambiguate entries.
inline u32 PackNameHash(std::string_view name, u32 a, u32 b) {
    u32 hash = 0;
    for (const unsigned char c : name) {
        a = (a * b) % 0x7ffffffeu;
        hash = (hash * a + CanonicalCharacter(c)) % 0x7fffffffu;
    }
    return hash;
}

inline bool ReadExactly(IFile& file, std::span<u8> bytes) {
    while (!bytes.empty()) {
        const auto size = file.Read(bytes.data(), bytes.size());
        if (size <= 0 || u64(size) > bytes.size()) return false;
        bytes = bytes.subspan(size);
    }
    return true;
}

struct Record {
    u64 offset{};
    u32 volume{}, size{};
    std::array<u8, 16> md5{};
};

class DatxIndex {
public:
    static std::shared_ptr<const DatxIndex> Read(IFile& file) {
        if (file.Size() < 65 || file.Size() > MaxPackSize) return {};
        std::vector<u8> data(file.Size());
        if (!ReadExactly(file, data) || std::memcmp(data.data(), "DATX", 4) ||
            Read32(data.data() + 4) != 4300) return {};
        const u32 chunk_size = Read32(data.data() + 0x24);
        const u32 count = Read32(data.data() + 0x38);
        const u32 dict_size = data[0x3c];
        if (!chunk_size || chunk_size > 0x40000 || !count || count > 1000000 ||
            dict_size > 128) return {};
        const size_t dictionary_end = 0x3d + 2 * dict_size;
        if (dictionary_end + 4 > data.size()) return {};
        const size_t names_start = dictionary_end + 4;
        const size_t names_size = Read32(data.data() + dictionary_end);
        if (names_size > data.size() - names_start) return {};
        const size_t names_end = names_start + names_size;
        if (data.size() - names_end < 4 ||
            Read32(data.data() + names_end) != 0x12345678u ||
            count > (data.size() - names_end - 4) / 32) return {};

        auto index = std::make_shared<DatxIndex>();
        index->chunk_size = chunk_size;
        index->first_seed = Read32(data.data() + 0x18);
        index->second_seed = Read32(data.data() + 0x1c);
        constexpr u64 old_layout = (1408492800ull + 11644473600ull) * 10000000ull;
        const unsigned shift = Read64(data.data() + 8) <= old_layout ? 8 : 16;
        const auto* records = data.data() + names_end + 4;
        index->items.reserve(count);
        size_t cursor = names_start, pending = 0;
        std::array<u8, 256> stack{};
        for (u32 i = 0; i < count; ++i) {
            auto name = DecodeName(data, dict_size, names_end, cursor, pending, stack);
            if (!name) return {};
            const auto* row = records + 32 * i;
            const u64 location = Read64(row);
            Record entry{.offset = location >> shift,
                         .volume = u32(location & ((u64{1} << shift) - 1)),
                         .size = Read32(row + 8)};
            std::copy_n(row + 16, entry.md5.size(), entry.md5.begin());
            index->items.push_back({Read32(row + 12), std::move(*name), entry});
        }
        if (!std::ranges::is_sorted(index->items, {}, &Item::hash)) return {};
        return index;
    }

    const Record* Find(std::string_view name) const {
        const auto hash = PackNameHash(name, first_seed, second_seed);
        const auto item = std::ranges::lower_bound(items, hash, {}, &Item::hash);
        if (item == items.end() || item->hash != hash || item->name != CanonicalName(name) ||
            (item + 1 != items.end() && (item + 1)->hash == hash) ||
            item->entry.size == 0 || item->entry.size > MaxPackSize) return nullptr;
        return &item->entry;
    }

    u32 ChunkSize() const { return chunk_size; }

private:
    struct Item {
        u32 hash;
        std::string name;
        Record entry;
    };

    static std::optional<std::string> DecodeName(std::span<const u8> data, u32 dict_size,
                                                 size_t names_end, size_t& cursor,
                                                 size_t& pending, std::span<u8> stack) {
        std::string name;
        for (unsigned steps = 0; steps < 2048; ++steps) {
            if (!pending && cursor >= names_end) return {};
            const auto token = pending ? stack[--pending] : data[cursor++];
            if (token >= 128) {
                const auto pair = token - 128;
                if (dict_size != 128 || pending > stack.size() - 2) return {};
                stack[pending++] = data[0x3d + dict_size + pair];
                stack[pending++] = data[0x3d + pair];
            } else if (token == 0) {
                return name;
            } else {
                if (name.size() == 255) return {};
                name.push_back(CanonicalCharacter(token));
            }
        }
        return {};
    }

    u32 chunk_size{}, first_seed{}, second_seed{};
    std::vector<Item> items;
};

inline bool ExpandLz4(std::span<const u8> input, std::span<u8> output) {
    size_t read = 0, written = 0;
    const auto extend = [&](size_t& count) {
        if (count != 15) return true;
        u8 next;
        do {
            if (read == input.size()) return false;
            next = input[read++];
            count += next;
        } while (next == 255);
        return true;
    };
    while (read < input.size()) {
        const u8 token = input[read++];
        size_t literal = token >> 4;
        if (!extend(literal) || literal > input.size() - read ||
            literal > output.size() - written) return false;
        std::copy_n(input.begin() + read, literal, output.begin() + written);
        read += literal;
        written += literal;
        if (read == input.size()) break;
        if (input.size() - read < 2) return false;
        const size_t distance = input[read] | size_t(input[read + 1]) << 8;
        read += 2;
        size_t match = token & 15;
        if (!extend(match) || distance == 0 || distance > written ||
            match + 4 > output.size() - written) return false;
        for (size_t i = 0; i < match + 4; ++i, ++written)
            output[written] = output[written - distance];
    }
    return written == output.size();
}

inline std::optional<std::vector<u8>> ReadPack(IFile& volume, u32 chunk_size, const Record& entry) {
    std::array<u8, 0x24> header{};
    if (!ReadExactly(volume, header) || std::memcmp(header.data(), "DATF", 4) ||
        std::memcmp(header.data() + 0x20, "CHNK", 4) ||
        Read32(header.data() + 0x1c) != chunk_size) return {};
    const u32 count = Read32(header.data() + 0x18);
    const u64 first = entry.offset / chunk_size;
    const u64 last = (entry.offset + entry.size - 1) / chunk_size;
    if (!count || count > 4000000 || last >= count) return {};
    std::vector<u8> table(count * 4 + 4);
    if (!ReadExactly(volume, table) || std::memcmp(table.data() + count * 4, "DATA", 4)) return {};
    u64 position = header.size() + table.size();
    for (u64 row = 0; row < first; ++row) position += Read32(table.data() + row * 4);
    const auto extent = volume.Size();
    std::vector<u8> output;
    output.reserve(entry.size);
    std::vector<u8> decoded(chunk_size), stored;
    for (u64 row = first; row <= last; ++row) {
        const u32 bytes = Read32(table.data() + row * 4);
        if (position > extent || bytes > extent - position || bytes > chunk_size + 4096) return {};
        if (bytes == 0) {
            std::ranges::fill(decoded, 0);
        } else if (!volume.Seek(position, Common::FS::SeekOrigin::SetOrigin)) {
            return {};
        } else if (bytes == chunk_size) {
            if (!ReadExactly(volume, decoded)) return {};
        } else {
            stored.resize(bytes);
            if (bytes <= 4 || !ReadExactly(volume, stored) || Read32(stored.data()) != chunk_size ||
                !ExpandLz4(std::span{stored}.subspan(4), decoded)) return {};
        }
        position += bytes;
        const u32 begin = row == first ? entry.offset % chunk_size : 0;
        const u32 end = row == last ? (entry.offset + entry.size - 1) % chunk_size + 1 : chunk_size;
        output.insert(output.end(), decoded.begin() + begin, decoded.begin() + end);
    }
    std::array<u8, EVP_MAX_MD_SIZE> digest{};
    unsigned size{};
    if (output.size() != entry.size ||
        !EVP_Digest(output.data(), output.size(), digest.data(), &size, EVP_md5(), nullptr) ||
        size != entry.md5.size() || !std::ranges::equal(entry.md5, std::span{digest}.first(size))) return {};
    return output;
}

class Entry final : public IFile {
public:
    explicit Entry(std::shared_ptr<const std::vector<u8>> bytes) : bytes(std::move(bytes)) {}
    s64 Read(void* dst, u64 size) override {
        size = position < bytes->size() ? std::min<u64>(size, bytes->size() - position) : 0;
        if (!size) return 0;
        std::memcpy(dst, bytes->data() + position, size);
        position += size;
        return size;
    }
    s64 Write(const void*, u64) override { return -1; }
    bool Seek(s64 offset, Common::FS::SeekOrigin origin) override {
        using Common::FS::SeekOrigin;
        const s64 base = origin == SeekOrigin::End ? bytes->size() :
            origin == SeekOrigin::CurrentPosition ? position : 0;
        if (offset < -base || offset > std::numeric_limits<s64>::max() - base) return false;
        position = base + offset;
        return true;
    }
    u64 Tell() const override { return position; }
    u64 Size() const override { return bytes->size(); }
    bool Flush() override { return true; }
    bool IsOpen() const override { return true; }

private:
    std::shared_ptr<const std::vector<u8>> bytes;
    u64 position{};
};

} // namespace Core::FileSys::DriveclubArchive
