"""Let FEX's command processor retire Spider-Man's scene readback before publishing its label."""
from pathlib import Path


def apply(root: Path) -> None:
    video = root / "src/video_core"

    def edit(relative: str, before: str, after: str) -> None:
        path = video / relative
        text = path.read_text()
        if text.count(before) != 1:
            raise ValueError(f"Spider-Man fence anchor changed in {relative}: {before[:90]!r}")
        path.write_text(text.replace(before, after))

    edit("renderer_vulkan/vk_rasterizer.h", "    void OnFence();", """    void OnFence();
    std::optional<u64> SubmitSpiderFenceReadback();""")
    edit("renderer_vulkan/vk_rasterizer.cpp", "void Rasterizer::OnFence() {",
         """std::optional<u64> Rasterizer::SubmitSpiderFenceReadback() {
    const auto tick = texture_cache.StageSpiderFenceReadback();
    if (tick) scheduler.Flush();
    return tick;
}

void Rasterizer::OnFence() {""")
    edit("amdgpu/liverpool.h", "namespace AmdGpu {\n\nstruct Liverpool {",
         "namespace AmdGpu {\n\nstruct PM4CmdWaitRegMem;\n\nstruct Liverpool {")
    edit("amdgpu/liverpool.h", "    void QueueGpuTask(Common::UniqueFunction<void>&& task);",
         """    void QueueGpuTask(Common::UniqueFunction<void>&& task);
    struct SpiderFenceLabel {
        VAddr address{};
        u64 value{};
        u32 bytes{};
    };
    void QueueOrPublishSpiderFence(Common::UniqueFunction<void>&& publish, bool allow_defer,
                                   SpiderFenceLabel label);
    bool RetireSpiderFence(bool wait = false);
    bool PendingSpiderFenceSatisfies(const PM4CmdWaitRegMem& wait) const;
    struct {
        u64 tick{};
        SpiderFenceLabel label;
        Common::UniqueFunction<void> publish;
    } spider_fence;""")
    edit("amdgpu/pm4_cmds.h", """        if (observed) *observed = value;
        switch (function.Value()) {""", """        if (observed) *observed = value;
        return TestValue(value);
    }

    bool TestValue(u32 value) const {
        switch (function.Value()) {""")
    cpu = "amdgpu/liverpool.cpp"
    edit(cpu, "void Liverpool::WriteFenceValue(void* address, u64 data, u32 num_bytes) {",
         METHODS + "\nvoid Liverpool::WriteFenceValue(void* address, u64 data, u32 num_bytes) {")
    edit(cpu, """    DrainDrawQueue();
    task.resume();
    if (task.done()) {""", """    DrainDrawQueue();
    if (!RetireSpiderFence()) return;
    task.resume();
    if (task.done()) {""")
    edit(cpu, """    while (num_commands) {
        DrainDrawQueue();
        draw_snapshot_valid=false;""", """    while (num_commands) {
        DrainDrawQueue();
        RetireSpiderFence(true);
        draw_snapshot_valid=false;""")
    edit(cpu, """    while (!dcb.empty()) {
        if(draw_pending_writes)DrainDrawQueue();
        ProcessCommands();

        const auto packet = ReadPm4Packet(dcb);""", """    const std::span<const u32> copied =
        owned_buffers ? std::span<const u32>{owned_buffers->first} : std::span<const u32>{};
    while (!dcb.empty()) {
        ProcessCommands();
        const bool owned_pm4 = port_registers && IsCopiedSpiderFenceCommand(dcb, copied);
        if (!owned_pm4) {
            // An indirect or borrowed packet, including its header, may overlap a writer.
            if (draw_pending_writes) DrainDrawQueue();
            while (!RetireSpiderFence()) {
                YIELD_GFX();
                ProcessCommands();
            }
        }
        const auto packet = ReadPm4Packet(dcb);""")
    edit(cpu, """        const auto* header = reinterpret_cast<const PM4Header*>(packet.data());
        const u32 type = header->type;

        switch (type) {""", """        const auto* header = reinterpret_cast<const PM4Header*>(packet.data());
        const u32 type = header->type;
        if (owned_pm4 && !CanDecodeBeforeSpiderFence(*header)) {
            // Register writes only update CP state. The draw worker owns captured snapshots.
            // Drain before accessing the pending fence state that the draw worker publishes.
            if (draw_pending_writes) DrainDrawQueue();
            if (type == 3 && header->type3.opcode == PM4ItOpcode::WaitRegMem &&
                packet.size_bytes() == sizeof(PM4CmdWaitRegMem) &&
                PendingSpiderFenceSatisfies(*reinterpret_cast<const PM4CmdWaitRegMem*>(header))) {
                dcb = dcb.subspan(packet.size());
                continue;
            }
            while (!RetireSpiderFence()) {
                YIELD_GFX();
                ProcessCommands();
            }
        }

        switch (type) {""")
    edit(cpu, """    DrainDrawQueue();
    // BACHATA_RELEASE026_OWNED_DCB_CCB:""", """    DrainDrawQueue();
    while (!RetireSpiderFence()) {
        YIELD_GFX();
        ProcessCommands();
    }
    // BACHATA_RELEASE026_OWNED_DCB_CCB:""")
    edit(cpu, """    while (!acb.empty()) {
        if(draw_pending_writes)DrainDrawQueue();
        ProcessCommands();

        auto* header""", """    while (!acb.empty()) {
        if(draw_pending_writes)DrainDrawQueue();
        ProcessCommands();
        while (!RetireSpiderFence()) {
            YIELD_ASC(vqid);
            ProcessCommands();
        }

        auto* header""")
    edit(cpu, """                QueueGpuTask([this,value] {
                    const auto* event_eos=&value;""", """                QueueGpuTask([this,value] {
                    static const bool eos_deferred = [] {
                        const auto* option = std::getenv("BB_EOS_DEFERRED");
                        return !option || option[0] != '0';
                    }();
                    const bool allow_defer =
                        eos_deferred && value.command != PM4CmdEventWriteEos::Command::GdsStore;
                    const auto label = value.command == PM4CmdEventWriteEos::Command::SignalFence
                        ? SpiderFenceLabel{reinterpret_cast<VAddr>(value.Address()), value.DataDWord(),
                                           sizeof(u32)}
                        : SpiderFenceLabel{};
                    QueueOrPublishSpiderFence([this, value] {
                    const auto* event_eos=&value;""")
    edit(cpu, """                });
                break;
            }
            case PM4ItOpcode::EventWriteEop:""", """                    }, allow_defer, label);
                });
                break;
            }
            case PM4ItOpcode::EventWriteEop:""")
    edit(cpu, """                QueueGpuTask([this,value] {
                    const auto* event_eop=&value;""", """                QueueGpuTask([this,value] {
                    SpiderFenceLabel label{};
                    const auto address = reinterpret_cast<VAddr>(value.Address<u32>());
                    if (value.data_sel == DataSelect::Data32Low) {
                        label = {address, value.DataDWord(), sizeof(u32)};
                    } else if (value.data_sel == DataSelect::Data64) {
                        label = {address, value.DataQWord(), sizeof(u64)};
                    }
                    QueueOrPublishSpiderFence([this, value] {
                    const auto* event_eop=&value;""")
    edit(cpu, """                    [] { Platform::IrqC::Instance()->Signal(Platform::InterruptId::GfxEop); });
                });""", """                    [] { Platform::IrqC::Instance()->Signal(Platform::InterruptId::GfxEop); });
                    }, true, label);
                });""")
    path = video / cpu
    text = path.read_text()
    # Keep the existing signal bodies, nested inside their new owner callbacks.
    start = text.index("            case PM4ItOpcode::EventWriteEos: {")
    stop = text.index("            case PM4ItOpcode::DmaData: {", start)
    cases = text[start:stop]
    for name, guard in (("eos", "allow_defer"), ("eop", "true")):
        first = cases.index(f"                    const auto* event_{name}=&value;")
        last = cases.index(f"                    }}, {guard}, label);", first)
        lines = cases[first:last].splitlines(keepends=True)
        lines[0] = "    " + lines[0]
        cases = cases[:first] + lines[0] + "".join("        " + line for line in lines[1:]) + cases[last:]
    path.write_text(text[:start] + cases + text[stop:])


METHODS = r'''// Stage B submits the exact scene copy. The command owner publishes its bytes and label
// after the timeline completes, retaining FEX's label invalidation on the owner.
void Liverpool::QueueOrPublishSpiderFence(Common::UniqueFunction<void>&& publish, bool allow_defer,
                                          SpiderFenceLabel label) {
    if (allow_defer && OnDrawThread() && rasterizer) {
        if (const auto tick = rasterizer->SubmitSpiderFenceReadback()) {
            ASSERT(!spider_fence.tick);
            spider_fence.tick = *tick;
            spider_fence.label = label;
            spider_fence.publish = std::move(publish);
            return;
        }
    }
    publish();
}

bool Liverpool::RetireSpiderFence(bool wait) {
    if (!spider_fence.tick) return true;
    auto& scheduler = rasterizer->GetScheduler();
    if (wait) {
        scheduler.Wait(spider_fence.tick);
    } else if (!scheduler.IsFree(spider_fence.tick)) {
        return false;
    }
    auto publish = std::move(spider_fence.publish);
    spider_fence.tick = 0;
    publish();
    cp_progress = true;
    return true;
}

bool Liverpool::PendingSpiderFenceSatisfies(const PM4CmdWaitRegMem& wait) const {
    const auto& label = spider_fence.label;
    if (!spider_fence.tick || label.bytes < sizeof(u32) ||
        wait.mem_space.Value() != PM4CmdWaitRegMem::MemSpace::Memory) return false;
    const auto address = wait.Address<VAddr>();
    if (address < label.address || address - label.address > label.bytes - sizeof(u32)) return false;
    const u32 value = static_cast<u32>(label.value >> ((address - label.address) * 8));
    return wait.TestValue(value);
}

static bool CanDecodeBeforeSpiderFence(const PM4Header& header) {
    if (header.type == 0 || header.type == 2) return true;
    if (header.type != 3) return false;
    switch (header.type3.opcode) {
    case PM4ItOpcode::SetConfigReg:
    case PM4ItOpcode::SetContextReg:
    case PM4ItOpcode::SetShReg:
    case PM4ItOpcode::SetUconfigReg:
        return true;
    default:
        return false;
    }
}

static bool IsCopiedSpiderFenceCommand(std::span<const u32> packet, std::span<const u32> copied) {
    if (copied.empty()) return false;
    const auto address = reinterpret_cast<std::uintptr_t>(packet.data());
    const auto base = reinterpret_cast<std::uintptr_t>(copied.data());
    if (address < base || address - base >= copied.size_bytes()) return false;
    return packet.size_bytes() <= copied.size_bytes() - (address - base);
}
'''
