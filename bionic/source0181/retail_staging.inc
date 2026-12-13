// Only completed, unleased buffers are eligible. A GC request may stop as
// soon as the required headroom is restored.
u64 StagingBufferPool::TrimForTexturePressure(u64 target, u64 age) {
    u64 reclaimed=0;
    for (auto& ring:rings) {
        auto& blocks=ring.blocks;
        for (size_t i=blocks.size(); i && reclaimed<target && blocks.size()>keep_blocks;) {
            const auto& block=blocks[--i];
            if(frame-block.last_used_frame<age || !scheduler.IsFree(block.buffer->LastTick())) continue;
            reclaimed+=block.buffer->SizeBytes();
            blocks.erase(blocks.begin()+i);
            if (i<ring.current) --ring.current;
            else if (i==ring.current) ring.current=0;
        }
    }
    for (auto& cache:large_caches) {
        if(reclaimed>=target) break;
        std::erase_if(cache,[&](const LargeBuffer& entry) {
            if(reclaimed>=target || entry.held || frame-entry.last_used_frame<age ||
               !scheduler.IsFree(entry.tick)) return false;
            reclaimed+=entry.buffer->SizeBytes();
            return true;
        });
    }
    return reclaimed;
}
