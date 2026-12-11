// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include <bit>

#include "video_core/amdgpu/regs.h"

namespace AmdGpu {

// bbport: register blocks written by a stretch of packets, and their values at its end. The
// draw-preparation scanner records one per submission so a worker reaches the state at the
// start of any later submission without replaying the packets in between.
struct RegDirty {
    static constexpr u32 BlockWords = 32;
    static constexpr u32 NumBlocks = Regs::NumRegs / BlockWords;
    // g2-arm64: bit words with a set-bit scan. std::bitset has no find-next outside libstdc++:
    // on Android (libc++) PostDraw tested all NumBlocks bits for every packet.
    struct BlockSet {
        static constexpr u32 NumWords = (NumBlocks + 63) / 64;
        std::array<u64, NumWords> words{};

        void set(u32 block) {
            words[block / 64] |= u64{1} << (block % 64);
        }
        bool test(u32 block) const {
            return (words[block / 64] >> (block % 64)) & 1;
        }
        bool any() const {
            u64 all = 0;
            for (const u64 word : words) {
                all |= word;
            }
            return all != 0;
        }
        void reset() {
            words.fill(0);
        }
        static constexpr size_t size() {
            return NumBlocks;
        }
        template <typename F>
        void ForEach(F&& f) const {
            for (u32 w = 0; w < NumWords; ++w) {
                for (u64 bits = words[w]; bits != 0; bits &= bits - 1) {
                    f(w * 64 + static_cast<u32>(std::countr_zero(bits)));
                }
            }
        }
    };
    BlockSet blocks;
    bool reset = false; ///< ClearState: defaults, then only the blocks marked after it

    void Mark(u32 word, u32 count) {
        if (count == 0 || word >= Regs::NumRegs) {
            return;
        }
        const u32 last = std::min(word + count, Regs::NumRegs) - 1;
        for (u32 block = word / BlockWords; block <= last / BlockWords; ++block) {
            blocks.set(block);
        }
    }
    template <typename T>
    void MarkField(const Regs& regs, const T& field) {
        const auto offset = reinterpret_cast<const u8*>(&field) -
                            reinterpret_cast<const u8*>(regs.reg_array.data());
        Mark(u32(offset / sizeof(u32)), u32((sizeof(T) + sizeof(u32) - 1) / sizeof(u32)));
    }
    void Clear() {
        blocks.reset();
        reset = false;
    }
};

} // namespace AmdGpu
