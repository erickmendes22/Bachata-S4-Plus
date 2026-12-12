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
    edit("amdgpu/liverpool.h", "    void QueueGpuTask(Common::UniqueFunction<void>&& task);",
         """    void QueueGpuTask(Common::UniqueFunction<void>&& task);
    void QueueOrPublishSpiderFence(Common::UniqueFunction<void>&& publish, bool allow_defer);
    bool RetireSpiderFence(bool wait = false);
    struct {
        u64 tick{};
        Common::UniqueFunction<void> publish;
    } spider_fence;""")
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
    edit(cpu, """        const auto packet = ReadPm4Packet(dcb);""", """        if (spider_fence.tick) {
            // Indirect or borrowed command buffers can themselves read guest memory.
            const std::span<const u32> copied =
                owned_buffers ? std::span<const u32>{owned_buffers->first} : std::span<const u32>{};
            if (!IsCopiedSpiderFenceCommand(dcb, copied)) {
                while (!RetireSpiderFence()) {
                    YIELD_GFX();
                    ProcessCommands();
                }
            }
        }
        const auto packet = ReadPm4Packet(dcb);""")
    edit(cpu, """        const auto* header = reinterpret_cast<const PM4Header*>(packet.data());
        const u32 type = header->type;

        switch (type) {""", """        const auto* header = reinterpret_cast<const PM4Header*>(packet.data());
        const u32 type = header->type;
        if (spider_fence.tick && !CanDecodeBeforeSpiderFence(*header)) {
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
                    QueueOrPublishSpiderFence([this, value] {
                    const auto* event_eos=&value;""")
    edit(cpu, """                });
                break;
            }
            case PM4ItOpcode::EventWriteEop:""", """                    }, allow_defer);
                });
                break;
            }
            case PM4ItOpcode::EventWriteEop:""")
    edit(cpu, """                QueueGpuTask([this,value] {
                    const auto* event_eop=&value;""", """                QueueGpuTask([this,value] {
                    QueueOrPublishSpiderFence([this, value] {
                    const auto* event_eop=&value;""")
    edit(cpu, """                    [] { Platform::IrqC::Instance()->Signal(Platform::InterruptId::GfxEop); });
                });""", """                    [] { Platform::IrqC::Instance()->Signal(Platform::InterruptId::GfxEop); });
                    }, true);
                });""")
    path = video / cpu
    text = path.read_text()
    # Keep the existing signal bodies, nested inside their new owner callbacks.
    start = text.index("            case PM4ItOpcode::EventWriteEos: {")
    stop = text.index("            case PM4ItOpcode::DmaData: {", start)
    cases = text[start:stop]
    for name, guard in (("eos", "allow_defer"), ("eop", "true")):
        first = cases.index(f"                    const auto* event_{name}=&value;")
        last = cases.index(f"                    }}, {guard});", first)
        lines = cases[first:last].splitlines(keepends=True)
        lines[0] = "    " + lines[0]
        cases = cases[:first] + lines[0] + "".join("        " + line for line in lines[1:]) + cases[last:]
    path.write_text(text[:start] + cases + text[stop:])


METHODS = r'''// Stage B submits the exact scene copy. The command owner publishes its bytes and label
// after the timeline completes, retaining FEX's label invalidation on the owner.
void Liverpool::QueueOrPublishSpiderFence(Common::UniqueFunction<void>&& publish, bool allow_defer) {
    if (allow_defer && OnDrawThread() && rasterizer) {
        if (const auto tick = rasterizer->SubmitSpiderFenceReadback()) {
            ASSERT(!spider_fence.tick);
            spider_fence.tick = *tick;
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
