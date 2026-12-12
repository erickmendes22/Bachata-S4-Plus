"""Adapt DRIVECLUB RunWriteData / StoreUntracked to the FEX recording owner."""
from pathlib import Path


def apply(root: Path):
    src = root / 'src/video_core'

    def edit(file, old, new):
        path = src / file
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError((file, old))
        path.write_text(text.replace(old, new))

    vk = 'renderer_vulkan/'
    cache = 'buffer_cache/buffer_cache'
    anchor = '    void InlineData(VideoCore::Buffer* dst, u64 offset, u32 value);'
    edit(vk+'vk_runtime.h', anchor, anchor+'''
    void InlineDriveWords(const VideoCore::Buffer* dst, u64 offset, const u32* data, u32 size);''')
    anchor = 'void Runtime::InlineData(VideoCore::Buffer* dst, u64 offset, u32 value) {'
    edit(vk+'vk_runtime.cpp', anchor, '''void Runtime::InlineDriveWords(const VideoCore::Buffer* dst, u64 offset, const u32* data, u32 size) {
    scheduler.EndRendering(Vulkan::OrderPassEndReason::InlineData);
    if (IsBufferAccessed(dst, offset, size, true)) FlushBarriers();
    scheduler.CommandBuffer().updateBuffer(dst->Handle(), offset, size, data);
    AccessBuffer(dst, offset, size, vk::PipelineStageFlagBits2::eCopy,
                 vk::AccessFlagBits2::eTransferWrite);
}

''' + anchor)
    anchor = '    void MarkGuestWriteWindow(VAddr addr,u64 size);'
    edit(cache+'.h', anchor, anchor+'''
    bool StoreDriveWords(VAddr address, const u32* data, u32 size);''')
    anchor = 'void BufferCache::InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks) {'
    edit(cache+'.cpp', anchor, '''bool BufferCache::StoreDriveWords(VAddr address, const u32* data, u32 size) {
    // Called only by the current recording owner after OnFence. The draw
    // FIFO already owns graphics payloads, and ASC executes synchronously.
    // A direct Vulkan update at this position preserves order with later
    // DMA, draws, dispatches and host reads, including overlapping stores.
    if (!size || size > 65536 || ((address | size) & 3) || address >= (1ull<<40) ||
        size > (1ull<<40)-address || (address>>12) != ((address+size-1)>>12)) return false;
    const auto generation = memory->MappingGeneration();
    const auto block = address >> block_shift;
    if ((generation & 1) || block != ((address+size-1)>>block_shift) ||
        !memory_tracker->IsRegionGpuModified(address,size) ||
        gpu_modified_ranges.Intersects(address,size)) return false;
    const auto* arena = address_space[block >> blocks_per_arena_page_shift];
    if (!arena || address < arena->cpu_addr ||
        address+size > arena->cpu_addr+arena->size_bytes) return false;
    bool resident = false;
    resident_ranges.ForEachInRange(block,block+1,[&](const Backing& backing) {
        resident |= backing.start <= block && block < backing.end;
    });
    if (!resident || texture_cache.ResolveImageReadbacks(address,size,true)) return false;
    texture_cache.NoteMetaShaderWrite(address,size);
    texture_cache.InvalidateMemory(address,size);
    if (gpu_modified_ranges.Intersects(address,size) ||
        !memory->TryWriteBackingAtGeneration(address,data,size,generation)) return false;
    runtime.InlineDriveWords(arena, address-arena->cpu_addr, data, size);
    return true;
}

''' + anchor)
    anchor = '    void OnFence();'
    edit(vk+'vk_rasterizer.h',anchor,anchor+'''
    bool StoreDriveWords(VAddr address, const u32* data, u32 size);''')
    anchor = 'void Rasterizer::OnFence() {'
    edit(vk+'vk_rasterizer.cpp', anchor, '''bool Rasterizer::StoreDriveWords(VAddr address, const u32* data, u32 size) {
    return BachataCompat::Driveclub() && size && address < (1ull<<40) &&
           size <= (1ull<<40)-address && IsMapped(address,size) &&
           buffer_cache.StoreDriveWords(address,data,size);
}

''' + anchor)
    lp = 'amdgpu/liverpool.cpp'
    anchor = '                    std::memcpy(reinterpret_cast<void*>(address),owned.data(),owned.size()*sizeof(u32));'
    edit(lp, anchor, '''                    if (rasterizer && rasterizer->StoreDriveWords(address, owned.data(),
                            static_cast<u32>(owned.size()*sizeof(u32)))) return;
''' + anchor)
    anchor = '                std::memcpy(write_data->Address<void*>(), write_data->data, data_size);'
    edit(lp, anchor, '''                if (rasterizer && rasterizer->StoreDriveWords(write_data->Address<VAddr>(),
                        write_data->data, data_size)) break;
''' + anchor)
