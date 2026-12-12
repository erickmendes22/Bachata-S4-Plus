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
    edit(memory, """s32 PS4_SYSV_ABI sceKernelMunmap(void* addr, u64 len) {
    LOG_INFO(Kernel_Vmm, "addr = {}, len = {:#x}", fmt::ptr(addr), len);""",
         """s32 PS4_SYSV_ABI sceKernelMunmap(void* addr, u64 len) {
    const auto level = BachataCompat::SpiderMan() ? Common::Log::Level::Debug
                                                 : Common::Log::Level::Info;
    LOG_GENERIC(Kernel_Vmm, level, "addr = {}, len = {:#x}", fmt::ptr(addr), len);""")

    thread = "common/thread.cpp"
    edit(thread, 'namespace Common {', """#ifdef __ANDROID__
#include <array>
#include <charconv>
#include <cstdlib>
#include <fstream>

#include "common/bachata_compat_profile.h"
#endif

namespace Common {

#ifdef __ANDROID__
namespace {
""" + RENDER_AFFINITY + """
} // namespace
#endif""")
    edit(thread, """    // Linux limits thread names to 15 characters""", """#ifdef __ANDROID__
    ApplyDaedalusRenderAffinity(name);
#endif
    // Linux limits thread names to 15 characters""")


RENDER_AFFINITY = r'''
bool IsPortRenderThread(std::string_view name) {
    return name == "shadPS4:GpuCommandProcessor" || name == "shadPS4:GpuDraw" ||
           name == "shadPS4:GpuRecorder" || name == "shadPS4:SwapPresent" ||
           name == "shadPS4:PresentThread";
}

cpu_set_t DefaultRenderMask(const cpu_set_t& allowed, const std::array<u32, 64>& frequencies) {
    cpu_set_t selected{};
    u32 slowest = UINT32_MAX;
    u32 fastest = 0;
    for (unsigned cpu = 0; cpu < frequencies.size(); ++cpu) {
        const auto frequency = frequencies[cpu];
        if (!frequency || !CPU_ISSET(cpu, &allowed)) continue;
        slowest = std::min(slowest, frequency);
        fastest = std::max(fastest, frequency);
    }
    // The Port only isolates rendering from a little cluster. On 8 Elite
    // tiers this leaves all permitted cores available to the scheduler.
    if (u64(slowest) * 4 >= u64(fastest) * 3) return selected;
    for (unsigned cpu = 0; cpu < frequencies.size(); ++cpu) {
        if (frequencies[cpu] > slowest && CPU_ISSET(cpu, &allowed)) CPU_SET(cpu, &selected);
    }
    return selected;
}

cpu_set_t ExplicitRenderMask(const cpu_set_t& allowed, std::string_view text) {
    cpu_set_t selected{};
    while (!text.empty()) {
        const auto take_cpu = [&text](unsigned& cpu) {
            const auto result = std::from_chars(text.data(), text.data() + text.size(), cpu);
            if (result.ec != std::errc{} || cpu >= CPU_SETSIZE) return false;
            text.remove_prefix(result.ptr - text.data());
            return true;
        };
        unsigned first{}, last{};
        if (!take_cpu(first)) return {};
        last = first;
        if (text.starts_with('-')) {
            text.remove_prefix(1);
            if (!take_cpu(last) || last < first) return {};
        }
        for (unsigned cpu = first; cpu <= last; ++cpu) {
            if (CPU_ISSET(cpu, &allowed)) CPU_SET(cpu, &selected);
        }
        if (text.empty()) break;
        if (!text.starts_with(',') || text.size() == 1) return {};
        text.remove_prefix(1);
    }
    return selected;
}

void ApplyDaedalusRenderAffinity(std::string_view name) {
    if (Libraries::Kernel::g_curthread || !IsPortRenderThread(name) ||
        !(BachataCompat::SpiderMan() || BachataCompat::EldenRing())) return;
    cpu_set_t allowed{};
    if (sched_getaffinity(0, sizeof(allowed), &allowed) != 0) return;
    const auto* explicit_mask = std::getenv("BB_RENDER_CPUS");
    cpu_set_t selected{};
    if (explicit_mask && *explicit_mask) {
        selected = ExplicitRenderMask(allowed, explicit_mask);
    } else {
        static const auto frequencies = [] {
            std::array<u32, 64> result{};
            for (unsigned cpu = 0; cpu < result.size(); ++cpu) {
                std::ifstream input(fmt::format(
                    "/sys/devices/system/cpu/cpu{}/cpufreq/cpuinfo_max_freq", cpu));
                input >> result[cpu];
            }
            return result;
        }();
        selected = DefaultRenderMask(allowed, frequencies);
    }
    if (CPU_COUNT(&selected) && !CPU_EQUAL(&selected, &allowed) &&
        sched_setaffinity(0, sizeof(selected), &selected) == 0) {
        LOG_INFO(Common, "Daedalus render affinity for {}: {} CPUs", name, CPU_COUNT(&selected));
    }
}
'''
