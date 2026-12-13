# SPDX-License-Identifier: GPL-2.0-or-later
"""Adapt Daedalus mobile residency, staging and binding reuse to the FEX renderer."""
from pathlib import Path
import shutil
from port_retail_specific import change

def apply(src):
    here=Path(__file__).parent
    gpu=src/'video_core'
    tex=gpu/'texture_cache/texture_cache.cpp'
    vk=gpu/'renderer_vulkan'
    pool=vk/'vk_staging_buffer_pool.cpp'
    for name in ('retail_budget_policy.h','retail_gc.h'):
        shutil.copyfile(here/name,tex.parent/name)
    change(tex.with_suffix('.h'),'#include <mutex>', '#include <mutex>\n#include "retail_gc.h"')
    change(tex.with_suffix('.h'),'    u64 gc_tick = 0;', '    RetailGc::State retail_gc;\n    u64 gc_tick = 0;')
    change(tex,'serial=="CUSA00785" || BachataCompat::IsSpiderMan(serial)',
               'serial=="CUSA00785" || BachataCompat::IsRetailPort(serial)')
    s=tex.read_text()
    old=s[s.index('void TextureCache::GarbageCollectImages()'):s.index('void TextureCache::GarbageCollectSamplers()')]
    body=old.replace('    const auto now=std::chrono::steady_clock::now();',(here/'retail_gc.inc').read_text())
    body=body.replace('if (instance.CanReportMemoryUsage() && sample)', 'if (!retail && instance.CanReportMemoryUsage() && sample)')
    body=body.replace('    size_t num_deletions = 0;', '    size_t num_deletions = 0, visits = 0;')
    body=body.replace('ticks_to_destroy = std::min(ticks_to_destroy, gc_tick);','''ticks_to_destroy = std::min(ticks_to_destroy, gc_tick);
        visits=0;
        if (retail) ticks_to_destroy=gc_tick-retail_gc.Cutoff(gc_tick,pressured,
            total_used_memory>=critical_gc_memory,aggresive,spider,drive);''')
    body=body.replace('if (num_deletions == 0)', 'if (num_deletions == 0 || (retail && ++visits>256))')
    body=body.replace('        --num_deletions;', '        if (!retail) --num_deletions;')
    body=body.replace('        if (tiled && download) {','''        if (retail && download && (tiled || !pressured)) {
            lru_cache.Touch(image.lru_id,gc_tick);
            return false;
        }
        if (retail) --num_deletions;
        if (tiled && download) {''')
    body=body.replace('DownloadImageMemory(image_id, AmdGpu::BachataOrderNoMsaa());',
                      'DownloadImageMemory(image_id, retail || AmdGpu::BachataOrderNoMsaa());')
    change(tex,old,body)
    change(tex,'    total_used_memory -= Common::AlignUp(image.info.guest_size, 1024);',
               '''    const u64 released=Common::AlignUp(image.info.guest_size, 1024);
    total_used_memory-=std::min(total_used_memory,released);''')
    change(pool.with_suffix('.h'),'    void TickFrame();','''    void TickFrame();
    u64 TrimForTexturePressure(u64 target,u64 age=120);''')
    change(pool.with_suffix('.h'),'    u64 frame = 0;', '''    u64 frame = 0;
    bool retail{}, first_fit{};
    size_t keep_blocks{};''')
    change(pool,'#include "common/elf_info.h"', '#include "common/elf_info.h"\n#include "common/bachata_title_ids.h"')
    change(pool,'    : instance{instance_}, scheduler{scheduler_} {}','''    : instance{instance_}, scheduler{scheduler_} {
    const auto serial=Common::ElfInfo::Instance().GameSerial();
    retail=BachataCompat::IsRetailPort(serial);
    first_fit=retail && !BachataCompat::IsDriveclub(serial);
    keep_blocks=first_fit?4:32;
    // Android shares RAM with FEX. Pay first-touch cost during initialization
    // only when above the donor's relaxed-memory threshold.
    if (retail) {
        const auto ram=RetailGc::Read();
        if (ram.valid && ram.available>2048*RetailGc::MiB && ram.psi<1 &&
            (!ram.total || ram.free>ram.total/10*6)) {
            auto& ring=rings[u32(MemoryType::HostUncached)];
            for (unsigned i=0;i<8;++i) {
                auto buffer=std::make_unique<VideoCore::StreamBuffer>(
                    instance,scheduler,MemoryType::HostUncached,BLOCK_SIZE);
                buffer->pooled_completion=first_fit;
                std::ranges::fill(buffer->mapped_data,0);
                ring.blocks.push_back(Block{std::move(buffer),frame});
            }
        }
    }
}''')
    change(pool,'#include "common/bachata_title_ids.h"', '#include "common/bachata_title_ids.h"\n#include "video_core/texture_cache/retail_gc.h"')
    change(pool,'    Ring& ring = rings[u32(type)];','''    Ring& ring = rings[u32(type)];
    if (retail) unsynchronized=false;''')
    change(pool,'    for (size_t i = 0; i < ring.blocks.size(); ++i) {\n        const size_t index = (ring.current + i) % ring.blocks.size();',
           '''    const auto search=[&] {
    const size_t start=first_fit?0:ring.current;
    for (size_t i = 0; i < ring.blocks.size(); ++i) {
        const size_t index = (start + i) % ring.blocks.size();''')
    change(pool,'    if (!best) {\n        if (!ring.blocks.empty() && unsynchronized) {','''    };
    search();
    if (!best && first_fit && !ring.blocks.empty()) {
        scheduler.GetWorkSemaphore()->Refresh();
        search();
    }
    if (!best) {
        if (!ring.blocks.empty() && unsynchronized) {''')
    change(pool,'            ring.current = ring.blocks.size() - 1;', '''            best->buffer->pooled_completion=first_fit;
            ring.current = ring.blocks.size() - 1;''')
    change(pool,'void StagingBufferPool::TickFrame() {\n    ++frame;', (here/'retail_staging.inc').read_text()+'''
void StagingBufferPool::TickFrame() {
    ++frame;
    if(retail) {
        TrimForTexturePressure(UINT64_MAX,first_fit?600:3000);
        PublishStats();
        return;
    }''')
    buf=gpu/'buffer_cache/buffer.cpp'
    change(buf.with_suffix('.h'),'struct StreamBuffer : public Buffer {','''struct StreamBuffer : public Buffer {
    bool pooled_completion{};''')
    change(buf,'''        if (!scheduler.IsFree(watch.tick) && !allow_wait) {
            return false;
        }
        scheduler.Wait(watch.tick);''','''        // The pool refreshes once after a failed sweep, never once per block.
        if (pooled_completion) {
            if (!scheduler.GetWorkSemaphore()->IsFree(watch.tick)) {
                if (!allow_wait) return false;
                scheduler.Wait(watch.tick);
            }
        } else {
            if (!scheduler.IsFree(watch.tick) && !allow_wait) return false;
            scheduler.Wait(watch.tick);
        }''')

    mem=src/'core/memory.cpp'
    shutil.copyfile(here/'retail_release.h',mem.parent/'retail_release.h')
    change(mem,'#include "core/bachata_dmem_ranges.h"', '''#include "core/bachata_dmem_ranges.h"
#include "core/retail_release.h"''')
    change(mem,'''        auto& new_dmem_area = dmem_handle->second;
        new_dmem_area.dma_type = PhysicalMemoryType::Free;''','''        auto& new_dmem_area = dmem_handle->second;
        if ((new_dmem_area.dma_type == PhysicalMemoryType::Allocated ||
             new_dmem_area.dma_type == PhysicalMemoryType::Mapped) &&
            BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial())) {
            BachataDmem::ReleaseBytes(impl.BackingBase()+phys_addr,size);
        }
        new_dmem_area.dma_type = PhysicalMemoryType::Free;''')
    change(mem,'                std::memset(unmap_hardware_address, 0, size_in_dma);','''                if (BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial()))
                    BachataDmem::ReleaseBytes(unmap_hardware_address,size_in_dma);
                else
                    std::memset(unmap_hardware_address, 0, size_in_dma);''')
    change(vk/'vk_rasterizer.cpp','''static bool OrderRenderStateMemoEnabled() {
#ifdef __ANDROID__
    return Common::ElfInfo::Instance().GameSerial() == "CUSA00785";''','''static bool OrderRenderStateMemoEnabled() {
#ifdef __ANDROID__
    const auto serial=Common::ElfInfo::Instance().GameSerial();
    return serial=="CUSA00785" || BachataCompat::IsRetailPort(serial);''')

    change(vk/'vk_pipeline_cache.cpp','#include "common/bachata_progress.h"',
           '#include "common/bachata_progress.h"\n#include "common/thread.h"')
