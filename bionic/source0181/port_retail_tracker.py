# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-title tracker granularity and Elden Ring write-window transactions."""
from pathlib import Path
from port_retail_specific import change


def apply(src):
    folder = src / 'video_core/buffer_cache'
    c = folder / 'buffer_cache.cpp'
    h = folder / 'buffer_cache.h'
    raster = src / 'video_core/renderer_vulkan/vk_rasterizer.cpp'
    tracker = folder / 'memory_tracker.h'
    change(tracker, 'explicit MemoryTracker(PageManager& tracker_)\n        : tracker{&tracker_},',
           '''explicit MemoryTracker(PageManager& tracker_,std::string_view title={})
        : region_bits{BachataCompat::IsEldenRing(title) ? 20u :
                      BachataCompat::IsRetailPort(title) ? 22u : unsigned(HIGHER_PAGE_BITS)},
          region_size{1ULL<<region_bits}, tracker{&tracker_},''')
    change(c, 'memory_tracker{std::make_unique<MemoryTracker>(tracker)},',
           '''memory_tracker{std::make_unique<MemoryTracker>(tracker,
          Common::ElfInfo::Instance().GameSerial())},''')
    change(tracker, '''    bool IsRegionCpuModified(VAddr cpu_addr, u64 size) noexcept {
        return IteratePages(cpu_addr, size, [](RegionManager* manager, u64 offset, u64 size) {
            return manager->template IsRegionModified<Type::CPU>(offset, size);
        });
    }''', '''    bool IsRegionCpuModified(VAddr cpu_addr, u64 size) noexcept {
        auto dirty=[](RegionManager* manager, u64 offset, u64 bytes) {
            return manager->template IsRegionModified<Type::CPU>(offset,bytes);
        };
        // A new region begins CPU-dirty, including on the first stream query.
        if (region_bits!=HIGHER_PAGE_BITS) return IteratePages<true>(cpu_addr,size,dirty);
        return IteratePages(cpu_addr,size,dirty);
    }

    // Elden Ring: combine the faulting page and its mapped neighbours into
    // one watcher update. Mixed ownership uses the existing split path.
    bool TryGuestWriteWindow(VAddr address,u64 bytes,u64 window) noexcept {
        if (!window || window>region_size || window<BYTES_PER_PAGE ||
            (window&(window-1)) || !bytes || bytes>window-(address&(window-1))) return false;
        return IteratePages(address&~(window-1),window,[](RegionManager* manager,u64 off,u64 n) {
            const auto bounds=manager->GetBounds(off,n);
            manager->Lock(bounds);
            const bool available=!manager->template IsRegionModified<Type::GPU>(off,n);
            if (available)
                manager->template ChangeRegionState<StateOp::Set,StateOp::None,false>(off,n);
            manager->Unlock(bounds);
            return available;
        });
    }''')
    change(h, '    void GuestStore(VAddr address, u64 size);',
           '''    void GuestStore(VAddr address, u64 size);
    bool TryGuestWriteWindow(VAddr address,u64 bytes,u64 window);''')
    anchor='void BufferCache::GuestStore(VAddr address, u64 size) {'
    change(c,anchor,'''bool BufferCache::TryGuestWriteWindow(VAddr address,u64 bytes,u64 window) {
    return memory_tracker->TryGuestWriteWindow(address,bytes,window);
}

'''+anchor)
    change(raster, '    if (guest_fault && !assume_locks) buffer_cache.GuestStore(addr,size);',
           '''    const bool merged_window = guest_fault && !assume_locks && BachataCompat::EldenRing() &&
        IsMapped(Common::AlignDown(addr,256_KB),256_KB) &&
        buffer_cache.TryGuestWriteWindow(addr,size,256_KB);
    if (guest_fault && !assume_locks) {
        if (!merged_window) buffer_cache.GuestStore(addr,size);
    }''')
    change(raster, '        if(IsMapped(begin,span)) buffer_cache.MarkGuestWriteWindow(begin,span);',
           '        if(!merged_window && IsMapped(begin,span)) buffer_cache.MarkGuestWriteWindow(begin,span);')
    change(tracker,'#include <deque>', '''#include <deque>
#include <memory>
#include "common/bachata_title_ids.h"''')
    change(tracker, '    PageManager* tracker;', '''    const unsigned region_bits;
    const u64 region_size;
    PageManager* tracker;''')
    change(tracker, '    std::array<std::atomic<RegionManager*>, NUM_HIGH_PAGES> top_tier{};',
           '''    struct Leaf { std::array<std::atomic<RegionManager*>,256> slots{}; };
    std::array<std::atomic<Leaf*>, (1ULL<<(MAX_CPU_PAGE_BITS-20))/256> leaves{};
    std::deque<Leaf> storage;
    RegionManager* Lookup(u64 index) const {
        auto* leaf=leaves[index>>8].load(std::memory_order_acquire);
        return leaf ? leaf->slots[index&255].load(std::memory_order_acquire) : nullptr;
    }''')
    change(tracker,'top_tier[page>>HIGHER_PAGE_BITS].load(std::memory_order_acquire)',
           'Lookup(page>>region_bits)')
    change(tracker,'top_tier[page_index].load(std::memory_order_acquire)','Lookup(page_index)')
    change(tracker,'top_tier[page_index].load(std::memory_order_relaxed)','Lookup(page_index)')
    change(tracker,'        top_tier[page_index].store(new_manager,std::memory_order_release);',
           '''        auto& entry=leaves[page_index>>8];
        auto* leaf=entry.load(std::memory_order_relaxed);
        if (!leaf) {
            leaf=&storage.emplace_back();
            entry.store(leaf,std::memory_order_release);
        }
        leaf->slots[page_index&255].store(new_manager,std::memory_order_release);''')
    change(tracker,'        const u64 offset=page&HIGHER_PAGE_MASK;',
                   '        const u64 offset=page&(region_size-1);')
    change(tracker,'''            held.items.reserve((size+(cpu_addr&HIGHER_PAGE_MASK)+HIGHER_PAGE_SIZE-1)
                               /HIGHER_PAGE_SIZE);''',
           '            held.items.reserve((size+(cpu_addr&(region_size-1))+region_size-1)>>region_bits);')
    change(tracker,'cpu_address >> HIGHER_PAGE_BITS','cpu_address >> region_bits')
    change(tracker,'cpu_address & HIGHER_PAGE_MASK','cpu_address & (region_size-1)')
    change(tracker,'HIGHER_PAGE_SIZE - page_offset','region_size - page_offset')
    change(tracker,'page_index << HIGHER_PAGE_BITS','page_index << region_bits')
    change(tracker,'std::construct_at(&last_pool[i], tracker, 0);',
           'std::construct_at(&last_pool[i], tracker, 0, region_bits==20);')
    region = folder / 'region_manager.h'
    (folder/'region_lock.h').write_bytes(Path(__file__).with_name('elden_region_lock.h').read_bytes())
    change(region,'#include "common/adaptive_mutex.h"',
           '#include "common/adaptive_mutex.h"\n#include "video_core/buffer_cache/region_lock.h"')
    change(region,'explicit RegionManager(PageManager* tracker_, VAddr cpu_addr_)',
           'explicit RegionManager(PageManager* tracker_, VAddr cpu_addr_, bool elden=false)')
    change(region,'readbacks_mode{EmulatorSettings.GetReadbacksMode()} {',
           '''readbacks_mode{EmulatorSettings.GetReadbacksMode()} {
#ifdef __linux__
        mutex.fast=elden;
#else
        (void)elden;
#endif''')
    change(region, '    LockType mutex;', '''#ifdef __linux__
    struct {
        bool fast{};
        RegionLock futex;
        LockType normal;
        void lock() { if (fast) futex.lock(); else normal.lock(); }
        void unlock() { if (fast) futex.unlock(); else normal.unlock(); }
    } mutex;
#else
    LockType mutex;
#endif''')
