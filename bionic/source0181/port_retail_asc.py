"""Ordered ASC releases and PM4 continuation ownership in the FEX draw FIFO."""
from pathlib import Path


def apply(root: Path):
    folder = root / 'src/video_core/amdgpu'
    cpp = folder / 'liverpool.cpp'
    header = folder / 'liverpool.h'

    def edit(path, old, new):
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError((path,old))
        path.write_text(text.replace(old, new))

    edit(header, '        static constexpr size_t Pm4BufferSize = 1024;\n', '')
    edit(header, '        std::array<u32, Pm4BufferSize> tmp_packet;\n        u32 tmp_dwords;',
         '        std::vector<u32> tmp_packet{};\n        u32 tmp_dwords{};')
    anchor = '            next_dw_off = header->type3.NumWords() + 1 - queue.tmp_dwords;'
    edit(cpp, anchor, anchor+'''
            if (next_dw_off > acb.size()) {
                // The continuation itself may be fragmented again. Never
                // read into an unsubmitted ring segment or lose earlier words.
                std::memcpy(queue.tmp_packet.data()+queue.tmp_dwords, acb.data(), acb.size_bytes());
                queue.tmp_dwords += static_cast<u32>(acb.size());
                if constexpr (!is_indirect)
                    AdvanceReadPointer(queue.read_addr, acb.size(), queue.ring_size_dw);
                break;
            }''')
    anchor = '            std::memcpy(queue.tmp_packet.data(), acb.data(), acb.size_bytes());'
    edit(cpp,anchor,'            queue.tmp_packet.resize(next_dw_off);\n'+anchor)
    edit(cpp, '''    while (!acb.empty()) {
        if(draw_pending_writes)DrainDrawQueue();''','''    const auto asc_title = Common::ElfInfo::Instance().GameSerial();
    const bool retail_asc = BachataCompat::IsRetailPort(asc_title);
    const bool drive_asc = BachataCompat::IsDriveclub(asc_title);
    static const bool sync_asc = [] {
        const auto* sync = std::getenv("BB_ASC_SYNC_FENCES");
        return sync && sync[0]=='1';
    }();
    while (!acb.empty()) {
        if (draw_pending_writes && !draw_writes.unknown)
            OrderGuestRead(VAddr(acb.data()), acb.size_bytes());
        if(draw_pending_writes && draw_writes.unknown)DrainDrawQueue();''')
    edit(cpp, '''        // ASC side effects are synchronous barriers. Only private register
        // updates and captured dispatches may run ahead of the GPU worker.
        switch(opcode) {''','''        const bool record_release = opcode == PM4ItOpcode::ReleaseMem && retail_asc &&
            !sync_asc && rasterizer && header->type3.NumWords()+1 >= sizeof(PM4CmdReleaseMem)/4 &&
            reinterpret_cast<const PM4CmdReleaseMem*>(header)->data_sel.Value() != DataSelect::GdsMemStore;
        // Side effects with guest pointers stay synchronous unless the FIFO
        // owns the payload. Never transfer queue or ring references.
        switch(opcode) {
        case PM4ItOpcode::ReleaseMem:
            if (!record_release) DrainDrawQueue();
            break;
        case PM4ItOpcode::Nop:
        case PM4ItOpcode::EventWrite:
        case PM4ItOpcode::AcquireMem:
        case PM4ItOpcode::SetQueueReg:
            if (!retail_asc) DrainDrawQueue();
            break;
        case PM4ItOpcode::WriteData:
            if (!drive_asc) DrainDrawQueue();
            break;''')
    anchor = '            auto task = ProcessCompute<true>('
    start = cpp.read_text().index(anchor)
    end = cpp.read_text().index('        case PM4ItOpcode::DmaData:',start)
    before = cpp.read_text()[start:end]
    edit(cpp,before,before.replace('            break;', '            task.handle.destroy();\n            break;'))
    edit(cpp,'                ASSERT(set_size <= sizeof(ComputeProgram));','''                const auto offset = (set_data->reg_offset - 0x200) * sizeof(u32);
                if (set_size > sizeof(ComputeProgram)-offset) {
                    LOG_ERROR(Lib_GnmDriver, "Invalid ASC register range offset={} bytes={}",offset,set_size);
                    break;
                }''')
    anchor = '            const u32 data_size = (header->type3.count.Value() - 2) * 4;'
    edit(cpp, anchor, '''            if (header->type3.NumWords() < 4) break;
''' + anchor + '''
            if (drive_asc && !write_data->wr_one_addr.Value() && DrawPipelineEnabled()) {
                const auto address = write_data->Address<VAddr>();
                std::vector<u32> words(write_data->data,write_data->data+data_size/4);
                QueueGpuTask([this,address,words=std::move(words),data_size] {
                    rasterizer->OnFence();
                    if (!rasterizer->StoreDriveWords(address,words.data(),data_size))
                        std::memcpy(reinterpret_cast<void*>(address),words.data(),data_size);
                });
                break;
            }''')
    anchor = '            const auto* release_mem = reinterpret_cast<const PM4CmdReleaseMem*>(header);'
    edit(cpp,anchor, '''            if (header->type3.NumWords()+1 < sizeof(PM4CmdReleaseMem)/4) {
                LOG_ERROR(Lib_GnmDriver, "Invalid ASC RELEASE_MEM length");
                break;
            }
''' + anchor+'''
            if (record_release && DrawPipelineEnabled()) {
                // The ring can be reused immediately after RPTR moves.
                QueueGpuTask([this,release=*release_mem,pipe_id=queue.pipe_id] {
                    rasterizer->OnFence();
                    release.SignalFence(
                        [pipe_id] {
                            Platform::IrqC::Instance()->Signal(static_cast<Platform::InterruptId>(pipe_id));
                        },
                        [](VAddr,u16,u16) { UNREACHABLE(); },
                        [this](void* dst,u64 data,u32 bytes) {
                            if (BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial()))
                                rasterizer->InvalidateMemory(VAddr(dst),bytes,true);
                            WriteFenceValue(dst,data,bytes);
                        });
                });
                break;
            }''')
    cmds = folder/'pm4_cmds.h'
    anchor = '    void SignalFence(auto&& signal_irq, auto&& gds_to_mem) const {'
    edit(cmds,anchor,anchor+'''
        SignalFence(signal_irq, gds_to_mem, [](void* dst,u64 value,u32 bytes) {
            if (bytes == sizeof(u32)) *static_cast<u32*>(dst) = static_cast<u32>(value);
            else *static_cast<u64*>(dst) = value;
        });
    }

    void SignalFence(auto&& signal_irq, auto&& gds_to_mem, auto&& write) const {''')
    for value,kind in [('DataDWord','u32'),('DataQWord','u64'),('GetGpuClock64','u64'),('GetGpuPerfCounter','u64')]:
        edit(cmds,f'            *Address<{kind}*>() = {value}();',
             f'            write(Address<void*>(), {value}(), sizeof({kind}));')

    # Reuse the captured graphics DMA operation. Dispatch argument patches
    # remain CP-local and must never reach the recording thread as a copy.
    edit(header, 'struct PM4CmdWaitRegMem;', 'struct PM4CmdWaitRegMem;\nstruct PM4DmaData;')
    anchor = '    struct SpiderFenceLabel {'
    edit(header, anchor, '    void QueueCapturedDma(const PM4DmaData& packet);\n'+anchor)
    text = cpp.read_text()
    first = text.index('                QueueGpuTask([this,value] {\n                    const auto* dma_data=&value;')
    end = text.index('                });', first)+len('                });')
    operation = text[first:end]
    import textwrap
    edit(cpp, operation, '                QueueCapturedDma(value);')
    anchor = 'void Liverpool::WriteFenceValue('
    edit(cpp, anchor, '''void Liverpool::QueueCapturedDma(const PM4DmaData& value) {
''' + textwrap.indent(textwrap.dedent(operation), '    ') + '''
}

''' + anchor)
    edit(cpp,'        case PM4ItOpcode::WriteData:\n            if (!drive_asc)', '''        case PM4ItOpcode::DmaData:
        case PM4ItOpcode::WriteData:
            if (!drive_asc)''')
    anchor = '''            ASSERT(dma_data->command.das == 0);
            if (dma_data->src_sel == DmaDataSrc::Data && dma_data->dst_sel == DmaDataDst::Gds) {'''
    edit(cpp,anchor,'''            ASSERT(dma_data->command.das == 0);
            if (drive_asc && DrawPipelineEnabled()) {
                const bool from_memory = dma_data->src_sel == DmaDataSrc::Memory ||
                                         dma_data->src_sel == DmaDataSrc::MemoryUsingL2;
                const bool to_memory = dma_data->dst_sel == DmaDataDst::Memory ||
                                       dma_data->dst_sel == DmaDataDst::MemoryUsingL2;
                if (from_memory && to_memory) {
                    const VAddr dst = dma_data->DstAddress<VAddr>();
                    constexpr auto bytes = sizeof(PM4CmdDispatchIndirect::GroupDimensions);
                    if (dma_data->NumBytes() == bytes && dst >= base_addr+sizeof(PM4Header) &&
                        dst-base_addr < acb_size && bytes <= acb_size-(dst-base_addr)) {
                        OrderGuestRead(dst-sizeof(PM4Header),sizeof(PM4Header));
                        const auto* patch = reinterpret_cast<const PM4Header*>(dst-sizeof(PM4Header));
                        if (patch->type == 3 && patch->type3.opcode == PM4ItOpcode::DispatchDirect) {
                            indirect_patches.emplace_back(patch,dma_data->SrcAddress<VAddr>());
                            break;
                        }
                    }
                }
                QueueCapturedDma(*dma_data);
                break;
            }
            if (dma_data->src_sel == DmaDataSrc::Data && dma_data->dst_sel == DmaDataDst::Gds) {''')

    # Check the wire length before touching a selector, including ASC
    # packets assembled from multiple submissions. Ignore trailing padding.
    anchor = '            if (opcode == PM4ItOpcode::IndirectBuffer && packet.size() != 4) {'
    edit(cpp,anchor,'''            if ((opcode == PM4ItOpcode::WriteData && count < 4) ||
                (opcode == PM4ItOpcode::DmaData && packet.size_bytes() < sizeof(PM4DmaData)) ||
                (opcode == PM4ItOpcode::EventWriteEop && packet.size_bytes() < sizeof(PM4CmdEventWriteEop)) ||
                (opcode == PM4ItOpcode::EventWriteEos && packet.size_bytes() < sizeof(PM4CmdEventWriteEos))) {
                LOG_ERROR(Lib_GnmDriver, "Truncated graphics memory packet {:#x}", dcb.front());
                dcb = dcb.subspan(packet.size());
                continue;
            }
''' + anchor)
    edit(cpp,'''            ASSERT(write_data->dst_sel.Value() == 2 || write_data->dst_sel.Value() == 5);
            if (header->type3.NumWords() < 4) break;''','''            if (header->type3.NumWords() < 4) break;
            ASSERT(write_data->dst_sel.Value() == 2 || write_data->dst_sel.Value() == 5);''')
    anchor = '            const auto* dma_data = reinterpret_cast<const PM4DmaData*>(header);'
    edit(cpp,anchor,'            if (header->type3.NumWords()+1 < sizeof(PM4DmaData)/4) break;\n'+anchor)
    anchor = '            const auto set_size = (header->type3.NumWords() - 1) * sizeof(u32);'
    edit(cpp,anchor,'            if (header->type3.NumWords() < 2) break;\n'+anchor)
