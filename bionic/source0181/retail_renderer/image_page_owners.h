// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <cstdint>
#include <map>
#include <unordered_map>
#include <limits>
#include <cstdlib>
#include <iterator>
#include <algorithm>

namespace VideoCore {
// The PageManager needs one texture-cache write watch while any live image
// owns a page. Individual image lifetimes are kept here, not in its byte-sized
// shared counter. No protection transition is dropped on overlapping images.
class ImagePageOwners {
public:
    using Word = std::uint64_t;
    struct Range {
        Word begin{}, end{};
        bool operator==(const Range&) const = default;
        explicit operator bool() const { return begin < end; }
    };
    static constexpr Word Page = 4096;

    template<class Protect>
    void Sync(Word owner, Word begin, Word end, Protect&& protect) {
        Require(owner != 0);
        Range next{};
        if (begin && begin < end) {
            Require(end <= (Word{1} << 40));
            next = {begin & ~(Page-1), (end + Page-1) & ~(Page-1)};
        }
        const auto found = owners.find(owner);
        const Range previous = found == owners.end() ? Range{} : found->second;
        if (previous == next) return;
        const auto delta = [&](Range a, Range b, bool add) {
            if (!a) return;
            if (!b || b.begin >= a.end || a.begin >= b.end) {
                Adjust(a.begin, a.end, add, protect);
                return;
            }
            if (a.begin < b.begin) Adjust(a.begin, b.begin, add, protect);
            if (b.end < a.end) Adjust(b.end, a.end, add, protect);
        };
        // Preserve continuous coverage during a transfer or extension.
        delta(next, previous, true);
        delta(previous, next, false);
        if (next) owners.insert_or_assign(owner, next);
        else if (found != owners.end()) owners.erase(found);
    }
    bool HasOwner(Word uid) const { return owners.contains(uid); }
    Word Count(Word address) const {
        return std::prev(runs.upper_bound(address))->second;
    }
    std::size_t RunCount() const { return runs.size(); }

private:
    static void Require(bool valid) { if (!valid) std::abort(); }
    using Runs = std::map<Word, Word>;
    Runs runs{{0,0}};
    std::unordered_map<Word, Range> owners;
    Runs::iterator Split(Word at) {
        const auto after = runs.upper_bound(at);
        const auto before = std::prev(after);
        if (before->first == at) return before;
        return runs.emplace_hint(after, at, before->second);
    }
    template<class Protect>
    void Adjust(Word begin, Word end, bool add, Protect& protect) {
        if (begin == end) return;
        Require(begin < end && begin % Page == 0 && end % Page == 0);
        auto first = Split(begin);
        const auto last = Split(end);
        Word pending_begin = 0, pending_end = 0;
        const auto flush = [&] {
            if (pending_begin < pending_end) protect(pending_begin, pending_end-pending_begin, add);
            pending_begin = pending_end = 0;
        };
        for (auto it = first; it != last; ++it) {
            const auto old = it->second;
            Require(add ? old != std::numeric_limits<Word>::max() : old > 0);
            it->second = add ? old + 1 : old - 1;
            const bool transition = add ? old == 0 : it->second == 0;
            if (!transition) { flush(); continue; }
            if (pending_begin == pending_end) pending_begin = it->first;
            pending_end = std::next(it)->first;
        }
        flush();
        // Collapse redundant boundaries, including the end sentinel.
        auto it = runs.lower_bound(begin);
        if (it != runs.begin()) --it;
        auto next = std::next(it);
        while (next != runs.end() && next->first <= end) {
            if (next->second == it->second) next = runs.erase(next);
            else { it = next; ++next; }
        }
    }
};
} // namespace VideoCore
