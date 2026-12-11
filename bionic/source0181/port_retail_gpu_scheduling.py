"""Use Android Port scheduling policies on the Bachata GPU queues."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(name: str, old: str, new: str) -> None:
        path = src / name
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"Retail GPU scheduling anchor changed in {name}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    renderer = "video_core/renderer_vulkan/"
    edit(renderer + "vk_presenter.cpp",
         """          return (!opt || opt[0]!='0') && (serial=="CUSA00785" || serial=="CUSA08809" || serial=="CUSA08034");""",
         """          return (!opt || opt[0]!='0') &&
              (serial=="CUSA00785" || serial=="CUSA08809" || serial=="CUSA08034" ||
               BachataCompat::IsSpiderMan(serial) || BachataCompat::IsEldenRing(serial));""")

    cp = "video_core/amdgpu/liverpool.cpp"
    edit(cp, """void Liverpool::BackoffCommandWait(std::stop_token stoken) {
    if (!SotcCommandWaitEnabled()) return;""", """void Liverpool::BackoffCommandWait(std::stop_token stoken) {
    const bool spider = BachataCompat::IsSpiderMan(Common::ElfInfo::Instance().GameSerial());
    if (!SotcCommandWaitEnabled() && !spider) return;""")
    edit(cp, """    if (cp_stalled / queues <= 32) {""", """    if (spider && cp_stalled / queues > 32) {
        // CP owns the PM4 stream. New submissions wake it, and labels written
        // directly by guest x86 code are still rechecked on a bounded timeout.
        const auto submits = num_submits.load(std::memory_order_relaxed);
        std::unique_lock lk{submit_mutex};
        submit_cv.wait_for(lk, std::chrono::microseconds(50), [&] {
            return stoken.stop_requested() || num_commands.load(std::memory_order_relaxed) ||
                   num_submits.load(std::memory_order_relaxed) != submits;
        });
        return;
    }
    if (cp_stalled / queues <= 32) {""")
    edit(cp, """    if (!SotcCommandWaitEnabled()) return;
    if (first_poll) {""", """    if (!SotcCommandWaitEnabled() &&
        !BachataCompat::IsSpiderMan(Common::ElfInfo::Instance().GameSerial())) return;
    if (first_poll) {""")

    # The registered mapping/result pair is a routine operation during Spider-Man
    # streaming. Keep the diagnostic at Debug and all mapping failures visible.
    memory = "core/libraries/kernel/memory.cpp"
    path = src / memory
    text = path.read_text()
    start = text.index("s32 PS4_SYSV_ABI sceKernelMapNamedDirectMemory(")
    end = text.index("\n}", start)
    fn = text[start:end]
    if fn.count("LOG_INFO(Kernel_Vmm,") != 2:
        raise ValueError("Spider-Man streaming map diagnostics changed")
    fn = fn.replace("    LOG_INFO(Kernel_Vmm,", "    LOG_GENERIC(Kernel_Vmm, level,")
    open_body = fn.index("{\n") + 2
    fn = fn[:open_body] + """    const auto level = BachataCompat::SpiderMan() ? Common::Log::Level::Debug
                                                   : Common::Log::Level::Info;
""" + fn[open_body:]
    text = text[:start] + fn + text[end:]
    header = '#include "common/bachata_compat_profile.h"'
    if header not in text:
        text = text.replace('#include "common/logging/log.h"', header + '\n#include "common/logging/log.h"')
        if header not in text:
            raise ValueError("Spider-Man streaming map includes changed")
    path.write_text(text)
