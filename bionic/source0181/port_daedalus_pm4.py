"""Use the validated Daedalus PM4 packet and register rules in Liverpool."""
from pathlib import Path


def apply(root: Path) -> None:
    core = root / "src/video_core/amdgpu"
    (core / "pm4_stream.h").write_text(PM4_STREAM)
    header = core / "liverpool.h"
    h = header.read_text()
    signature = "std::shared_ptr<CmdBuffer> owned_buffers = {});\n    Task ProcessCeUpdate"
    if h.count(signature) != 1:
        raise ValueError("Daedalus graphics submit signature changed")
    header.write_text(h.replace(signature,
        "std::shared_ptr<CmdBuffer> owned_buffers = {},\n"
        "                         bool has_ce_commands = false);\n    Task ProcessCeUpdate"))
    liverpool = core / "liverpool.cpp"
    source = liverpool.read_text()

    def replace(old: str, new: str, count: int = 1) -> None:
        nonlocal source
        if source.count(old) != count:
            raise ValueError(f"Daedalus PM4 anchor changed: {old[:90]!r}")
        source = source.replace(old, new)

    replace('#include "video_core/amdgpu/pm4_cmds.h"',
            '#include "video_core/amdgpu/pm4_cmds.h"\n#include "video_core/amdgpu/pm4_stream.h"')
    replace("    const auto cpus=std::thread::hardware_concurrency();",
            "    auto cpus=std::thread::hardware_concurrency();")
    replace("""    auto* dst=&regs.reg_array[first];
    if (std::memcmp(dst,p,bytes)!=0) {""",
            """    if (!bytes || first >= Regs::NumRegs ||
        bytes > (Regs::NumRegs - first) * sizeof(u32)) {
        LOG_ERROR(Lib_GnmDriver, "Invalid graphics register write first={:#x} bytes={}", first, bytes);
        return;
    }
    auto* dst=&regs.reg_array[first];
    if (std::memcmp(dst,p,bytes)!=0) {""")
    replace("""        const auto* header = reinterpret_cast<const PM4Header*>(dcb.data());
        const u32 type = header->type;

        switch (type) {
        default:
            UNREACHABLE_MSG("Wrong PM4 type {}", type);
            break;
        case 0:
            UNREACHABLE_MSG("Unimplemented PM4 type 0, base reg: {}, size: {}",
                            header->type0.base.Value(), header->type0.NumWords());
            break;""", """        const auto packet = ReadPm4Packet(dcb);
        if (packet.empty()) {
            LOG_ERROR(Lib_GnmDriver, "Invalid graphics PM4 header {:#x}, remaining={}",
                      dcb.front(), dcb.size());
            break;
        }
        const auto* header = reinterpret_cast<const PM4Header*>(packet.data());
        const u32 type = header->type;

        switch (type) {
        case 0: {
            const u32 first = Pm4Type0Base(packet.front());
            const u32 end = first + packet.size() - 1;
            if (end <= Regs::NumRegs) {
                CopyDrawRegs(first, packet.data() + 1, (end - first) * sizeof(u32));
                constexpr u32 cs_first = Regs::ShRegWordOffset + 0x200;
                constexpr u32 cs_end = cs_first + sizeof(ComputeProgram) / sizeof(u32);
                const u32 overlap_first = std::max(first, cs_first);
                const u32 overlap_end = std::min(end, cs_end);
                if (overlap_first < overlap_end) {
                    auto* state = reinterpret_cast<u32*>(&mapped_queues[GfxQueueId].cs_state);
                    std::memcpy(state + (overlap_first - cs_first),
                                packet.data() + 1 + (overlap_first - first),
                                (overlap_end - overlap_first) * sizeof(u32));
                }
                ClearType0ExtentHints<ContextRegs>(first, end, last_cb_extent, last_db_extent);
            } else {
                LOG_ERROR(Lib_GnmDriver, "PM4 type 0 register range out of bounds: [{:#x}, {:#x})",
                          first, end);
            }
            dcb = dcb.subspan(packet.size());
            continue;
        }""")
    replace("""            const u32 count = header->type3.NumWords();
            const PM4ItOpcode opcode = header->type3.opcode;
            switch(opcode) {""",
            """            const u32 count = header->type3.NumWords();
            const PM4ItOpcode opcode = header->type3.opcode;
            if (count < 2 && (opcode == PM4ItOpcode::SetConfigReg ||
                              opcode == PM4ItOpcode::SetContextReg ||
                              opcode == PM4ItOpcode::SetShReg ||
                              opcode == PM4ItOpcode::SetUconfigReg)) {
                LOG_ERROR(Lib_GnmDriver, "Truncated graphics register packet {:#x}", dcb.front());
                dcb = dcb.subspan(packet.size());
                continue;
            }
            if (opcode == PM4ItOpcode::IndirectBuffer && packet.size() != 4) {
                LOG_ERROR(Lib_GnmDriver, "Invalid indirect graphics packet {:#x}", dcb.front());
                dcb = dcb.subspan(packet.size());
                continue;
            }
            switch(opcode) {""")
    replace("                if (nop->header.count.Value() == 0) {",
            "                if (count <= 1) {")
    replace("""                // created. The same applies to the depth targets. Fortunately, the guest always
                // sends a trailing NOP packet right after the context regs setup, so we can use the
                // heuristic below and extract the hint to determine actual resource dims.""",
            """                // created. GNM can provide the actual extent in a trailing NOP.
                const auto hint = [dcb](size_t offset, u32 fallback = 0) {
                    return dcb.size() >= offset + 2 && dcb[offset] == 0xc0001000
                               ? dcb[offset + 1] : fallback;
                };""")
    color_hint = """                        ASSERT_MSG(payload[nop_offset] == 0xc0001000,
                                   "NOP hint is missing in CB setup sequence");
                        last_cb_extent[col_buf_id].raw = payload[nop_offset + 1];"""
    replace(color_hint + """
                    } else {""",
            """                        last_cb_extent[col_buf_id].raw = hint(packet.size());
                    } else {""")
    replace(color_hint,
            """                        last_cb_extent[col_buf_id].raw =
                            hint(packet.size(), last_cb_extent[col_buf_id].raw);""")
    replace("""                        ASSERT_MSG(payload[20] == 0xc0001000,
                                   "NOP hint is missing in DB setup sequence");
                        last_db_extent.raw = payload[21];""",
            """                        last_db_extent.raw = hint(22);""")
    replace("""                if (set_data->reg_offset >= 0x200 &&
                    set_data->reg_offset <= (0x200 + sizeof(ComputeProgram) / 4)) {
                    ASSERT(set_size <= sizeof(ComputeProgram));
                    auto* addr = reinterpret_cast<u32*>(&mapped_queues[GfxQueueId].cs_state) +
                                 (set_data->reg_offset - 0x200);
                    std::memcpy(addr, header + 2, set_size);""",
            """                constexpr u32 cs_end = 0x200 + sizeof(ComputeProgram) / sizeof(u32);
                const u32 offset = set_data->reg_offset;
                if (offset >= 0x200 && offset < cs_end) {
                    if (count - 1 > cs_end - offset) {
                        LOG_ERROR(Lib_GnmDriver, "Compute register range exceeds graphics CS state");
                        break;
                    }
                    auto* addr = reinterpret_cast<u32*>(&mapped_queues[GfxQueueId].cs_state) +
                                 (offset - 0x200);
                    std::memcpy(addr, header + 2, set_size);""")
    replace("            dcb = NextPacket(dcb, count + 1);\n            break;",
            "            dcb = dcb.subspan(packet.size());\n            break;")
    replace("""    std::span<const u32> dcb, std::shared_ptr<CmdBuffer> owned_buffers) {
    FIBER_ENTER(dcb_task_name);""",
            """    std::span<const u32> dcb, std::shared_ptr<CmdBuffer> owned_buffers,
    bool has_ce_commands) {
    FIBER_ENTER(dcb_task_name);""")
    replace("    auto task = ProcessGraphics(dcb, owned_buffers);",
            "    auto task = ProcessGraphics(dcb, owned_buffers, !ccb.empty());")
    replace("                    {indirect_buffer->Address<const u32>(), indirect_buffer->ib_size});",
            "                    {indirect_buffer->Address<const u32>(), indirect_buffer->ib_size},\n"
            "                    owned_buffers, has_ce_commands);", count=1)
    replace("""            case PM4ItOpcode::WaitOnCeCounter: {
                bool first_poll = true;""",
            """            case PM4ItOpcode::WaitOnCeCounter: {
                // The Daedalus graphics submission only waits for a CE task it owns.
                if (!has_ce_commands &&
                    BachataCompat::IsEldenRing(Common::ElfInfo::Instance().GameSerial())) break;
                bool first_poll = true;""")
    replace("""            (enabled?"order_cpu_default":"fewer_than_8_cpus");
    }
    // The Vulkan recorder""",
            """            (enabled?"order_cpu_default":"fewer_than_8_cpus");
    } else if (BachataCompat::IsEldenRing(serial) || BachataCompat::IsSpiderMan(serial)) {
        const char* option = std::getenv("BB_DRAW_PIPE");
        // The FIFO owns captured state, ordered EOP/EOS tasks and drains
        // before a pending write can feed the next guest-dependent lookup.
        // Keep userfaultfd and debug-marker restrictions above this policy.
        enabled = !option || option[0] != '0';
        reason = enabled ? (option ? "environment_enabled" : "retail_ordered_fifo")
                         : "environment_disabled";
    } else if (BachataCompat::IsDriveclub(serial)) {
        const char* option = std::getenv("BB_DRAW_PIPE");
#ifdef __ANDROID__
        cpu_set_t allowed;
        CPU_ZERO(&allowed);
        if (sched_getaffinity(0, sizeof(allowed), &allowed) == 0) {
            cpus = std::max(1, CPU_COUNT(&allowed));
        }
#endif
        enabled = option && option[0] ? option[0] == '1' : cpus >= 8;
        reason = option && option[0] ? (enabled ? "environment_enabled" : "environment_disabled") :
            (enabled ? "driveclub_cpu_default" : "fewer_than_8_cpus");
    }
    // The Vulkan recorder""")
    replace('#include "common/elf_info.h"',
            '#include "common/bachata_title_ids.h"\n#include "common/elf_info.h"\n'
            '#ifdef __ANDROID__\n#include <sched.h>\n#endif')
    liverpool.write_text(source)


PM4_STREAM = r'''// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <span>

#include "common/types.h"
#include "video_core/amdgpu/regs.h"

namespace AmdGpu {

// Daedalus 64da09c: GNM can finish with a single-DWORD type-3 NOP.
constexpr u32 Pm4PacketDwords(u32 header) {
    const u32 count = (header >> 16) & 0x3fff;
    switch (header >> 30) {
    case 0: return count + 2;
    case 2: return 1;
    case 3: return ((count + 1) & 0x3fff) + 1;
    default: return 0;
    }
}

constexpr std::span<const u32> ReadPm4Packet(std::span<const u32> commands) {
    if (commands.empty()) return {};
    const u32 words = Pm4PacketDwords(commands.front());
    return words <= commands.size() ? commands.first(words) : std::span<const u32>{};
}

constexpr u32 Pm4Type0Base(u32 header) {
    return header & 0xffff;
}

template<class ContextRegs, class ColorExtents, class DepthExtent>
void ClearType0ExtentHints(u32 first, u32 end, ColorExtents& cb, DepthExtent& db) {
    if (end <= Regs::ContextRegWordOffset) return;
    const auto writes = [first, end](u32 reg) { return first <= reg && reg < end; };
    if (writes(ContextRegs::DbZInfo)) db.raw = 0;
    constexpr auto stride = ContextRegs::CbColor1Base - ContextRegs::CbColor0Base;
    for (u32 slot = 0; slot < NUM_COLOR_BUFFERS; ++slot) {
        if (writes(ContextRegs::CbColor0Base + slot * stride) ||
            writes(ContextRegs::CbColor0Cmask + slot * stride)) {
            cb[slot].raw = 0;
        }
    }
}

} // namespace AmdGpu
'''
