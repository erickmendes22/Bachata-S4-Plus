"""Order CP reads against queued storage writes in the shared FEX recorder."""
from pathlib import Path
import shutil


def apply(root: Path):
    src = root / "src"
    shutil.copyfile(Path(__file__).with_name("retail_renderer") / "ordered_guest_reads.h",
                    src / "common/ordered_guest_reads.h")

    def edit(name, old, new):
        p = src / name
        s = p.read_text()
        if s.count(old) != 1:
            raise ValueError((name, old, s.count(old)))
        p.write_text(s.replace(old, new))

    lp = 'video_core/amdgpu/liverpool.cpp'
    lh = 'video_core/amdgpu/liverpool.h'
    for name in (lh, 'core/memory.cpp', 'shader_recompiler/info.h',
                 'video_core/amdgpu/regs_shader.h', 'shader_recompiler/frontend/fetch_shader.cpp'):
        p = src / name
        p.write_text('#include "common/ordered_guest_reads.h"\n' + p.read_text())

    anchor = '    bool TryReadBacking(VAddr address, void* data, u64 size);'
    edit('core/memory.h', anchor,
         '    bool OrderedPhysicalSpan(VAddr address, u64 size, std::uint64_t& physical);\n' + anchor)
    anchor = 'bool MemoryManager::TryReadBacking(VAddr address, void* data, u64 size) {'
    edit('core/memory.cpp', anchor, '''bool MemoryManager::OrderedPhysicalSpan(VAddr address, u64 size, std::uint64_t& physical) {
    if (!size || size > UINT64_MAX-address) return false;
    std::shared_lock lk{mutex};
    if (!IsValidMapping(address)) return false;
    const auto& vma = FindVMA(address)->second;
    if (!HasPhysicalBacking(vma) || address < vma.base || size > vma.base+vma.size-address)
        return false;
    bool contiguous = true;
    u64 copied = 0;
    const bool mapped = VisitPhysicalSpans(vma, address, size, [&](u64 pos, u64 bytes) {
        if (!copied) physical = pos;
        if (pos != physical+copied) contiguous = false;
        copied += bytes;
    });
    return mapped && contiguous && copied == size;
}

''' + anchor + '''
    // Includes scalar and bulk SRT walks, hull constants and sharp tables.
    // Wait before taking the mapping lock. Stage B may need it to finish.
    BachataOrder::Read(address, size);''')
    info = 'shader_recompiler/info.h'
    anchor = '        std::memcpy(&data, base + dword_offset, sizeof(T));'
    edit(info, anchor, '''        if (ptr_index != IR::NumScalarRegs)
            BachataOrder::Read(VAddr(base + dword_offset), sizeof(T));
''' + anchor)
    anchor = '        memcpy(&tess_constants,'
    edit(info, anchor, '        BachataOrder::Read(tess_constants_addr, sizeof(tess_constants));\n' + anchor)
    regs = 'video_core/amdgpu/regs_shader.h'
    for anchor, expr in [
        ('    constexpr u32 token_mov_vcchi = 0xBEEB03FF;', 'VAddr(code), 2*sizeof(u32)'),
        ('        if (info->Valid()) {', 'VAddr(info), sizeof(BinaryInfo)'),
        ('    const u32* end = code + search_limit;', 'VAddr(code), search_limit*sizeof(u32)+sizeof(BinaryInfo)')]:
        pad = anchor[:len(anchor)-len(anchor.lstrip())]
        edit(regs, anchor, pad+'if (!std::is_constant_evaluated()) BachataOrder::Read('+expr+');\n'+anchor)
    anchor = '    const auto& bininfo = SearchBinaryInfo(code);'
    edit(regs, anchor, anchor+'\n    BachataOrder::Read(VAddr(code), bininfo.length);')
    anchor = '                                    std::memcpy(dest, std::bit_cast<const void*>(address), size);'
    edit(regs, anchor, '                                    BachataOrder::Read(address, size);\n'+anchor)
    fetch = 'shader_recompiler/frontend/fetch_shader.cpp'
    for n, pad in enumerate(('        ', '            ')):
        anchor = pad+f'const u32 word{n} = *(ptr++);'
        edit(fetch, anchor, pad+'BachataOrder::Read(VAddr(ptr), sizeof(u32));\n'+anchor)
    trans = 'shader_recompiler/frontend/translate/translate.cpp'
    anchor = '        GcnCodeSlice slice(code, code + std::numeric_limits<u32>::max());'
    edit(trans, anchor, '        BachataOrder::Read(0, UINT64_MAX); // unbounded debug decoder\n'+anchor)
    anchor = '    u64 draw_head{},draw_tail{};'
    edit(lh, anchor, anchor+'''
    BachataOrder::Writes draw_writes;
    std::atomic<u64> recorded_draws{};
    void OrderGuestRead(VAddr address, u64 size);
    void PruneDrawWrites();''')
    edit(lp, '        ++draw_tail;', '''        ++draw_tail;
        recorded_draws.store(draw_tail, std::memory_order_release);''')
    anchor = '    draw_pending_writes=false;\n}'
    edit(lp, anchor, '''    draw_writes.Clear();
    draw_pending_writes=false;
}
void Liverpool::PruneDrawWrites() {
    if (!draw_pending_writes || draw_writes.unknown) return;
    draw_writes.Retire(recorded_draws.load(std::memory_order_acquire));
    draw_pending_writes = draw_writes.count != 0;
}
void Liverpool::OrderGuestRead(VAddr address, u64 size) {
    if (!draw_pending_writes) return;
    PruneDrawWrites();
    if (!draw_pending_writes) return;
    const auto ticket = draw_writes.Dependency(*Core::Memory::Instance(), address, size);
    if (!ticket) return;
    if (ticket == UINT64_MAX) {
        DrainDrawQueue();
        return;
    }
    // Keep recorder ownership with Stage B. A consumer touching the GPU
    // still goes through the existing scheduler/barrier and fault paths.
    std::unique_lock lk{draw_mutex};
    Common::BachataProgress::WaitOnce(draw_cv, lk, [&]{ return draw_tail >= ticket; },
        [&]{ LOG_WARNING(Render_Vulkan, "BACHATA_GPU_WAIT ordered={} tail={}", ticket, draw_tail); });
    PruneDrawWrites();
}''')
    edit(lp, '    draw_pending_writes=true;', '''    draw_writes.unknown=true; // includes EOP/EOS, IRQ, GDS and DMA
    draw_pending_writes=true;''')
    edit(lp, '''    // The next SRT walk can depend on storage/image/DMA writes queued so far.
    // Resolve those first, including work not yet marked in the page tracker.
    if(draw_pending_writes)DrainDrawQueue();''', '''    const bool ordered = BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());
    if (draw_pending_writes && (!ordered || draw_writes.unknown)) DrainDrawQueue();
    PruneDrawWrites();
    BachataOrder::Scope order_scope{draw_pending_writes ? this : nullptr,
        [](void* cp, std::uint64_t addr, std::uint64_t bytes) {
            if (cp) static_cast<Liverpool*>(cp)->OrderGuestRead(addr, bytes);
        }};''')
    anchor = '    StartDrawWorker();\n    std::unique_lock lk{draw_mutex};\n    WaitDrawProgress(lk,false);\n    auto& op=draw_ring[draw_head%DrawQueueCapacity];\n    op.kind=kind;'
    edit(lp, anchor, '''    // Only immutable, linear V# stores have a known footprint. Resolve
    // their physical spans outside the FIFO mutex. Never narrow an image,
    // DMA, HLE with no declared output, or an indirect write by assumption.
    bool classified = false;
    if (!pipeline) draw_writes.unknown = true;
    if (pipeline) for (const auto* stage : pipeline->GetStages()) if (stage) {
        if (stage->uses_dma || stage->has_storage_images) draw_writes.unknown = true;
        for (const auto& image : stage->images)
            if (image.is_written || image.is_atomic) draw_writes.unknown = true;
        for (const auto& buffer : stage->buffers) if (buffer.is_written) {
            if (!ordered || buffer.IsSpecial() || buffer.is_formatted || kind==Kind::IndirectDispatch) {
                draw_writes.unknown = true;
                continue;
            }
            const auto sharp = buffer.GetSharp(*stage);
            if (sharp.swizzle_enable || !sharp.GetSize() ||
                (sharp.stride && u64(sharp.stride)*sharp.num_records != sharp.GetSize())) {
                draw_writes.unknown = true;
                continue;
            }
            classified = true;
            draw_writes.Track(*Core::Memory::Instance(), sharp.base_address, sharp.GetSize(), draw_head+1);
        }
    }
    if (compute && !classified) draw_writes.unknown = true;
''' + anchor)
    edit(lp, '''        draw_pending_writes|=stage->uses_dma || stage->has_storage_images;
        for(const auto& buffer:stage->buffers)draw_pending_writes|=buffer.is_written;
        for(const auto& image:stage->images)draw_pending_writes|=image.is_written;
    }
    draw_pending_writes|=compute || !pipeline;''', '''    }
    draw_pending_writes = draw_writes.unknown || draw_writes.count != 0;''')
    edit(lp, '''            // An indirect or borrowed packet, including its header, may overlap a writer.
            if (draw_pending_writes) DrainDrawQueue();''', '''            // Cover the header, payload and SET_CONTEXT_REG lookahead, even in IBs.
            if (draw_pending_writes && draw_writes.unknown) DrainDrawQueue();
            if (draw_pending_writes) OrderGuestRead(VAddr(dcb.data()), dcb.size_bytes());''')
    edit(lp, '            if (draw_pending_writes) DrainDrawQueue();\n            if (type == 3',
         '            if (draw_pending_writes && draw_writes.unknown) DrainDrawQueue();\n            if (type == 3')

    # While the CP owns publication a non-interrupting scene fence is
    # immutable. A borrowed stream must be checked before even the header
    # is touched, including the fallback readback and invalidation window.
    tc = 'video_core/texture_cache/texture_cache'
    anchor = '    std::optional<u64> StageSpiderFenceReadback();'
    edit(tc+'.h', anchor, anchor+'''
    bool IndependentSpiderCommands(VAddr commands, u64 size, VAddr label, u32 width, u64 tick);''')
    anchor = 'std::optional<u64> TextureCache::StageSpiderFenceReadback() {'
    edit(tc+'.cpp', anchor, '''bool TextureCache::IndependentSpiderCommands(VAddr commands, u64 size, VAddr label, u32 width, u64 tick) {
    std::scoped_lock image_lock{mutex};
    std::scoped_lock downloads{download_images_mutex};
    const auto& staged = spider_scene_readback;
    if (!staged.staging.buffer || staged.tick != tick || download_images.size() != 1) return false;
    const auto& image = slot_images[*download_images.begin()];
    if (image.image_uid != staged.image_uid || !IsSpiderSceneReadbackImage(image) ||
        image.backing->backing_uid != staged.backing_uid ||
        !runtime.SpiderReadbackUnchanged(staged.backing_uid)) return false;
    return BachataOrder::IndependentSceneRead(*Core::Memory::Instance(), commands, size,
        label, width, image.info.guest_address, image.info.guest_size, staged.mapping_generation);
}

''' + anchor)
    p = src / (tc+'.cpp')
    p.write_text('#include "common/ordered_guest_reads.h"\n' + p.read_text())
    edit(lh, '        u32 bytes{};\n    };\n    void QueueOrPublishSpiderFence',
         '        u32 bytes{};\n        bool interrupt{};\n    };\n    void QueueOrPublishSpiderFence')
    anchor = '                    QueueOrPublishSpiderFence([this, value] {\n                        const auto* event_eop=&value;'
    edit(lp, anchor, '''                    label.interrupt = value.int_sel.Value() != InterruptSelect::None;
''' + anchor)
    anchor = '        if (!owned_pm4) {\n            // Cover the header'
    edit(lp, anchor, '''        bool independent_pm4 = false;
        if (!owned_pm4) {
            // Cover the header''')
    anchor = '''            if (draw_pending_writes) OrderGuestRead(VAddr(dcb.data()), dcb.size_bytes());
            while (!RetireSpiderFence()) {'''
    edit(lp, anchor, '''            if (draw_pending_writes) OrderGuestRead(VAddr(dcb.data()), dcb.size_bytes());
            if (spider_fence.tick && !spider_fence.label.interrupt && spider_fence.label.bytes) {
                independent_pm4 = rasterizer->GetTextureCache().IndependentSpiderCommands(
                    VAddr(dcb.data()), dcb.size_bytes(), spider_fence.label.address,
                    spider_fence.label.bytes, spider_fence.tick);
            }
            while (!independent_pm4 && !RetireSpiderFence()) {''')
    edit(lp, '        if (owned_pm4 && !CanDecodeBeforeSpiderFence(*header)) {',
         '        if ((owned_pm4 || independent_pm4) && !CanDecodeBeforeSpiderFence(*header)) {')
    anchor = '''            while (!RetireSpiderFence()) {
                YIELD_GFX();
                ProcessCommands();
            }
        }

        switch (type)'''
    edit(lp, anchor, '''            while (!RetireSpiderFence()) {
                YIELD_GFX();
                ProcessCommands();
            }
            // Publishing a label may release a guest producer. Re-fetch
            // this consumer, including REWIND and indirect pointers.
            if (independent_pm4) continue;
        }

        switch (type)''')

    # The worker snapshot is a PM4 read too. A nested IB has no enqueue-time
    # ownership guarantee. Decode it live as in the three Android ports.
    edit(lh, 'bool has_ce_commands = false);', 'bool has_ce_commands = false, bool top_level = true);')
    edit(lp, '    bool has_ce_commands) {', '    bool has_ce_commands, bool top_level) {')
    edit(lp, 'owned_buffers, has_ce_commands);', 'owned_buffers, has_ce_commands, false);')
