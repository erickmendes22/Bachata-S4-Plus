// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <algorithm>
#include <array>
#include <cstdint>

// DRIVECLUB ordered guest reads, adapted to FEX aliasing. Only the CP touches
// the ledger. Positions refer to recorder completion, never GPU completion.
namespace BachataOrder {
using Word = std::uint64_t;
struct Scope {
    using Callback = void (*)(void*, Word, Word);
    inline static thread_local Scope* active{};
    Scope* previous = active;
    void* owner;
    Callback before;
    Scope(void* owner_, Callback before_) : owner(owner_), before(before_) { active = this; }
    Scope(const Scope&) = delete;
    ~Scope() { active = previous; }
};
inline void Read(Word addr, Word size) {
    if (auto* scope = Scope::active; scope && scope->before && size)
        scope->before(scope->owner, addr, size);
}
struct Writes {
    struct Span { Word first, last, ticket; };
    std::array<Span, 128> pending{};
    unsigned count{};
    Word generation{};
    bool unknown{};
    void Clear() { count = 0; unknown = false; }
    void Retire(Word completed) {
        unsigned n = 0;
        while (n < count && pending[n].ticket <= completed) ++n;
        if (n) {
            for (unsigned i = n; i < count; ++i) pending[i-n] = pending[i];
            count -= n;
        }
    }
    template<class Memory>
    void Track(Memory& memory, Word address, Word size, Word ticket) {
        if (unknown) return;
        if (!count) generation = memory.MappingGeneration();
        Word physical{};
        if ((generation & 1) || !address || !size || size > UINT64_MAX-address || count == pending.size() ||
            !memory.OrderedPhysicalSpan(address, size, physical) ||
            size > UINT64_MAX-physical || generation != memory.MappingGeneration()) {
            unknown = true;
            return;
        }
        // Include adjacent bytes on the same PS4 page tracked by BufferCache.
        pending[count++] = {physical & ~Word(16383), (physical+size-1) | Word(16383), ticket};
    }
    template<class Memory>
    Word Dependency(Memory& memory, Word address, Word size) const {
        if (unknown) return UINT64_MAX;
        if (!count) return 0;
        Word physical{};
        if ((generation & 1) || !address || !size || size > UINT64_MAX-address ||
            !memory.OrderedPhysicalSpan(address, size, physical) ||
            size > UINT64_MAX-physical || generation != memory.MappingGeneration())
            return UINT64_MAX;
        for (unsigned i = count; i; --i) {
            const auto& writer = pending[i-1];
            if (physical <= writer.last && physical+size > writer.first) return writer.ticket;
        }
        return 0;
    }
};

template<class Memory>
bool IndependentSceneRead(Memory& memory, Word commands, Word bytes, Word label,
                          Word width, Word scene, Word extent, Word generation) {
    constexpr Word window = 512 * 1024;
    if (!label || (width != 4 && width != 8) || (label & 3) ||
        label > UINT64_MAX-width || extent < 256*128*2 || (generation & 1) ||
        memory.MappingGeneration() != generation) return false;
    const Word first = label & ~(window-1);
    // InvalidateMemory can download a 512 KiB window or a wider request.
    Writes writes;
    writes.Track(memory, first, std::max(window, label-first+width), 1);
    writes.Track(memory, scene, extent, 1);
    return !writes.Dependency(memory,commands,bytes) && memory.MappingGeneration()==generation;
}
}
