"""PS4 guest signal, unwind and early RTC contracts from runtime_kernel.c and runtime_ss.c."""
from pathlib import Path


def apply(root: Path):
    lib = root / "src/core/libraries"

    def edit(name, old, new):
        path = lib / name
        s = path.read_text()
        if s.count(old) != 1:
            raise ValueError((name, old, s.count(old)))
        path.write_text(s.replace(old, new))

    ex = "kernel/threads/exception.cpp"
    edit(ex, '#include "common/arch.h"', '''#include "common/arch.h"
#include "common/bachata_compat_profile.h"
#include "common/elf_info.h"
#include "core/memory.h"''')
    edit(ex, '''    LOG_ERROR(Lib_Kernel, "(STUBBED) called, how = {}", how);
    return ORBIS_OK;''', '''    // The guest mask must never block host signals used by FEX and page tracking.
    if (!BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial())) return ORBIS_OK;
    static thread_local Sigset mask{};
    const Sigset requested = set ? *set : Sigset{};
    if (oset) *oset = mask;
    if (!set) return ORBIS_OK;
    if (how < 1 || how > 3) {
        *__Error() = POSIX_EINVAL;
        return ORBIS_FAIL;
    }
    for (unsigned i = 0; i < 4; ++i) {
        if (how == 1) mask.bits[i] |= requested.bits[i];
        else if (how == 2) mask.bits[i] &= ~requested.bits[i];
        else mask.bits[i] = requested.bits[i];
    }
    return ORBIS_OK;''')
    edit("kernel/kernel.cpp", """s32 PS4_SYSV_ABI _sigprocmask() {
    return ORBIS_OK;
}""", """s32 PS4_SYSV_ABI posix_sigprocmask(s32 how, const Sigset* set, Sigset* oset);""")
    edit("kernel/kernel.cpp", '"libkernel", _sigprocmask);', '"libkernel", posix_sigprocmask);')
    anchor = 'void RegisterException(Core::Loader::SymbolsResolver* sym) {'
    edit(ex, anchor, HELPERS + anchor + '''
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    if (BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial())) {
        LIB_FUNCTION("crb5j7mkk1c", "libkernel", 1, "libkernel", PortIsSignalReturn);
        LIB_FUNCTION("Fjc4-n1+y2g", "libkernel", 1, "libkernel", PortElfPhdrMatch);
        LIB_FUNCTION("Wl2o5hOVZdw", "libkernel", 1, "libkernel", PortPrintBacktrace);
    }
#endif''')
    cx = "libc_internal/libc_internal_cxa.cpp"
    edit(cx, '#include "core/guest_cpu/guest_callback.h"',
         '#include "core/guest_cpu/guest_callback.h"\n#include "common/bachata_compat_profile.h"\n#include "common/elf_info.h"')
    anchor = 'void RegisterFexLibcCxaAliases(Core::Loader::SymbolsResolver* sym) {'
    edit(cx, anchor, anchor + '''
    if (BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial())) {
        LIB_FUNCTION("kbw4UHHSYy0", "libkernel", 1, "libkernel", fex_libc_cxa_finalize);
    }''')
    edit("libs.cpp", '#include "core/libraries/font/fontft.h"',
         '#include "core/libraries/font/fontft.h"\n#include "core/libraries/rtc/rtc.h"')
    anchor = "        Libraries::LibcInternal::ForceRegisterLib(sym);"
    edit("libs.cpp", anchor, anchor + '''
        // All three ports bind the RTC table before original module entry.
        if (BachataCompat::IsRetailPort(game_info->GameSerial()) &&
            !std::filesystem::exists(game_specific_modules_path / "libSceRtc.sprx")) {
            Libraries::Rtc::RegisterLib(sym);
        }''')
    edit("../file_sys/fs.cpp", '    return extension == ".RPK" || extension == ".SMD";',
         '''    // An index entry must match the entire normalized path, volume,
    // size and digest. Never recurse on the index or its backing volumes.
    if (extension == ".DAT" || extension == ".NDX") return false;
    return path.find('/', 1 + path.find('/', 1)) != std::string_view::npos ||
           extension == ".RPK" || extension == ".SMD" || extension == ".DBG";''')


HELPERS = r"""
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
// The port does not install a guest signal trampoline for host JIT faults.
static s32 PS4_SYSV_ABI PortIsSignalReturn(u64) { return 0; }

static s32 PS4_SYSV_ABI PortPrintBacktrace() {
    LOG_WARNING(Lib_Kernel, "Guest requested a module backtrace");
    return ORBIS_OK;
}

struct PortPhdrInfo { u64 base, name, headers; u16 count; };
struct PortPhdr { u32 type, flags; u64 offset, vaddr, paddr, filesz, memsz, align; };
static_assert(sizeof(PortPhdr) == 56 && sizeof(PortPhdrInfo) == 32);

template<class Read>
static s32 MatchPortExecutable(u64 metadata, u64 address, Read read) {
    PortPhdrInfo info{};
    if (!metadata || !read(metadata, &info, sizeof(info)) || !info.headers) return 0;
    for (u32 i=0; i<info.count; ++i) {
        const u64 offset = u64(i)*sizeof(PortPhdr);
        PortPhdr ph{};
        if (offset > UINT64_MAX-info.headers ||
            !read(info.headers+offset, &ph, sizeof(ph))) return 0;
        if (ph.type!=1 || !(ph.flags&1) || ph.vaddr>UINT64_MAX-info.base) continue;
        const u64 begin=info.base+ph.vaddr;
        if (ph.memsz<=sizeof(u64) || ph.memsz>UINT64_MAX-begin) continue;
        if (begin<=address && address-begin<ph.memsz-sizeof(u64)) return 1;
    }
    return 0;
}

static s32 PS4_SYSV_ABI PortElfPhdrMatch(u64 metadata, u64 address) {
    return MatchPortExecutable(metadata,address,[](u64 at, void* dst, u64 size) {
        return Core::Memory::Instance()->TryReadBacking(at,dst,size);
    });
}
#endif

"""
