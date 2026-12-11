"""Use the Android ports' register interpreter in the FEX command processor."""

from pathlib import Path
import shutil


def apply(root: Path) -> None:
    gpu = root / "src/video_core/amdgpu"
    donor = Path(__file__).with_name("retail_renderer")
    for name in ("pm4_registers.h", "pm4_register_state.h"):
        shutil.copyfile(donor / name, gpu / name)

    ids = root / "src/common/bachata_title_ids.h"
    text = ids.read_text()
    namespace_end = text.rindex("}")
    ids.write_text(text[:namespace_end] + """constexpr bool IsRetailPort(std::string_view serial) {
    return IsSpiderMan(serial) || IsEldenRing(serial) || IsDriveclub(serial);
}
""" + text[namespace_end:])

    stream = gpu / "pm4_stream.h"
    stream.write_text(stream.read_text().replace("#include <span>", "#include <algorithm>\n#include <span>")
                      .replace("} // namespace AmdGpu", (donor / "write_pm4_type0.inc").read_text() +
                               "} // namespace AmdGpu"))
    path = gpu / "liverpool.cpp"
    source = path.read_text()
    begin = source.index("Liverpool::Task Liverpool::ProcessGraphics(")
    end = source.index("void Liverpool::AdvanceReadPointer(", begin)
    prefix, body, suffix = source[:begin], source[begin:end], source[end:]

    def change(old: str, new: str, count: int = 1) -> None:
        nonlocal body
        if body.count(old) != count:
            raise ValueError(f"Retail PM4 register anchor changed: {old[:96]!r}")
        body = body.replace(old, new)

    change("    FIBER_ENTER(dcb_task_name);", """    FIBER_ENTER(dcb_task_name);

    const bool port_registers = BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());
    const auto apply_port_registers = [this](std::span<const u32> words) {
        u64 unused_checksum = 0;
        if (!draw_snapshot_valid) {
            return ApplyGraphicsRegisterPacket<false>(regs, words, unused_checksum);
        }
        RegDirty dirty;
        if (!ApplyGraphicsRegisterPacket<false>(regs, words, unused_checksum, &dirty)) {
            return false;
        }
        if (dirty.reset) {
            draw_snapshot_valid = false;
        }
        dirty.blocks.ForEach([this](u32 block) {
            MarkDrawWords(block * RegDirty::BlockWords, RegDirty::BlockWords);
        });
        return true;
    };""")
    change("                CopyDrawRegs(first, packet.data() + 1, (end - first) * sizeof(u32));",
           """                if (port_registers) {
                    if (!apply_port_registers(packet)) {
                        dcb = dcb.subspan(packet.size());
                        continue;
                    }
                } else {
                    CopyDrawRegs(first, packet.data() + 1, (end - first) * sizeof(u32));
                }""")
    change("            switch(opcode) {", """            if (port_registers && !apply_port_registers(packet)) {
                LOG_ERROR(Lib_GnmDriver, "Invalid graphics register packet {:#x}", packet.front());
                dcb = dcb.subspan(packet.size());
                continue;
            }
            switch(opcode) {""")

    change("                regs.SetDefaults();\n                draw_snapshot_valid=false;",
           """                if (!port_registers) {
                    regs.SetDefaults();
                    draw_snapshot_valid = false;
                }""")
    change("                CopyDrawRegs(reg_addr,payload,(count-1)*sizeof(u32));",
           "                if (!port_registers) CopyDrawRegs(reg_addr, payload, (count - 1) * sizeof(u32));", 2)
    change("                } else {\n                    CopyDrawRegs(Regs::ShRegWordOffset+set_data->reg_offset,header+2,set_size);",
           "                } else if (!port_registers) {\n                    CopyDrawRegs(Regs::ShRegWordOffset + set_data->reg_offset, header + 2, set_size);")
    change("                CopyDrawRegs(Regs::UconfigRegWordOffset+set_data->reg_offset,header+2,(count-1)*sizeof(u32));",
           """                if (!port_registers) {
                    CopyDrawRegs(Regs::UconfigRegWordOffset + set_data->reg_offset, header + 2,
                                 (count - 1) * sizeof(u32));
                }""")

    # The port interpreter is the sole writer of these registers on the three
    # routes. The other titles retain their original dirty-word behavior.
    for first, last in (
        ("const auto* index_type = reinterpret_cast<const PM4CmdDrawIndexType*>(header);",
         "MarkDrawBytes(&regs.index_buffer_type,sizeof(regs.index_buffer_type));"),
        ("const auto* num_instances = reinterpret_cast<const PM4CmdDrawNumInstances*>(header);",
         "MarkDrawBytes(&regs.num_instances,sizeof(regs.num_instances));"),
        ("const auto* index_base = reinterpret_cast<const PM4CmdDrawIndexBase*>(header);",
         "MarkDrawBytes(&regs.index_base_address,sizeof(regs.index_base_address));"),
        ("const auto* index_size = reinterpret_cast<const PM4CmdDrawIndexBufferSize*>(header);",
         "MarkDrawBytes(&regs.num_indices,sizeof(regs.num_indices));"),
    ):
        start = body.index("                " + first)
        stop = body.index("                " + last, start) + 16 + len(last)
        block = body[start:stop]
        change(block, "                if (!port_registers) {\n" +
               "\n".join("    " + line for line in block.splitlines()) + "\n                }")
    for opcode in ("DrawIndex2", "DrawIndexOffset2", "DrawIndexAuto"):
        start = body.index("            case PM4ItOpcode::" + opcode + ": {")
        stop = body.index("                break;\n            }", start)
        block = body[start:stop]
        # Only DrawIndexOffset2 consumes an operand after register replay.
        if opcode != "DrawIndexOffset2":
            a = block.index("                const auto* draw_index")
        else:
            a = block.index("                regs.max_index_size")
        b = block.index("                if (DebugState.DumpingCurrentReg())")
        c = block.index("                MarkDrawBytes(")
        d = block.index("                QueueDirectDraw(")
        condition = "                if (!port_registers) {\n"
        assignments = "".join("    " + line for line in block[a:b].splitlines(keepends=True))
        marks = "".join("    " + line for line in block[c:d].splitlines(keepends=True))
        change(block, block[:a] + condition + assignments + "                }\n" + block[b:c] +
               condition + marks + "                }\n" + block[d:])
    change("""                    regs.cp_strmout_cntl.offset_update_done=1;
                    MarkDrawBytes(&regs.cp_strmout_cntl,sizeof(regs.cp_strmout_cntl));""",
           """                    if (!port_registers) {
                        regs.cp_strmout_cntl.offset_update_done = 1;
                        MarkDrawBytes(&regs.cp_strmout_cntl, sizeof(regs.cp_strmout_cntl));
                    }""")
    anchor = '#include "video_core/amdgpu/pm4_stream.h"'
    if prefix.count(anchor) != 1:
        raise ValueError("Retail PM4 include anchor changed")
    prefix = prefix.replace(anchor, '#include "video_core/amdgpu/pm4_registers.h"\n' + anchor)
    path.write_text(prefix + body + suffix)
