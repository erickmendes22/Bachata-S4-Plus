"""Check the FEX imports and the guest-only signal and program header contracts."""
from pathlib import Path
import subprocess
import tempfile
from test_pending_poll import function


def check_runtime(src):
    lib = src / 'core/libraries'
    ex = (lib / 'kernel/threads/exception.cpp').read_text()
    init = (lib / 'libs.cpp').read_text()
    assert init.index('Libraries::Rtc::RegisterLib(sym)') < init.index('BIONIC_BOOT_STAGE=LIBC_HLE_END')
    for nid, name in [('crb5j7mkk1c','PortIsSignalReturn'),('Fjc4-n1+y2g','PortElfPhdrMatch'),
                      ('Wl2o5hOVZdw','PortPrintBacktrace')]:
        assert f'LIB_FUNCTION("{nid}", "libkernel", 1, "libkernel", {name})' in ex
    assert '"6xVpy0Fdq+I", "libkernel", 1, "libkernel", posix_sigprocmask' in (lib/'kernel/kernel.cpp').read_text()
    assert '"kbw4UHHSYy0", "libkernel", 1, "libkernel", fex_libc_cxa_finalize' in (lib/'libc_internal/libc_internal_cxa.cpp').read_text()
    body = ex[ex.index("struct PortPhdrInfo"):ex.index("static s32 PS4_SYSV_ABI PortElfPhdrMatch")]
    body += function(ex, 'static s32 PS4_SYSV_ABI PortIsSignalReturn(')
    body += function(ex, 's32 PS4_SYSV_ABI posix_sigprocmask(')
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp)/'signals'
        subprocess.run(['c++','-std=c++20','-Werror','-Wall','-pthread','-x','c++','-','-o',str(binary)],
                       input=TEST.replace('@BODY@',body),text=True,check=True)
        subprocess.run([str(binary)],check=True)


TEST = r"""
#include <cstdint>
#include <cassert>
#include <cstring>
#include <thread>
#define PS4_SYSV_ABI
using u16=uint16_t;using u32=uint32_t;using u64=uint64_t;using s32=int;
struct Sigset {u32 bits[4];};
constexpr int ORBIS_OK=0,ORBIS_FAIL=-1,POSIX_EINVAL=22;
namespace Common {struct ElfInfo {
    static ElfInfo Instance(){return {};}
    int GameSerial(){return 0;}
};}
namespace BachataCompat {bool retail=true;bool IsRetailPort(int){return retail;}}
int err;
int* __Error(){return &err;}
@BODY@
int main(){
    assert(!PortIsSignalReturn(0x8000001ee));
    Sigset s{{8,0,0,1}},old{};
    BachataCompat::retail=false;
    assert(posix_sigprocmask(3,&s,&old)==0);
    BachataCompat::retail=true;
    assert(posix_sigprocmask(3,&s,&old)==0 && !old.bits[0]);
    std::thread t([]{Sigset m{};assert(!posix_sigprocmask(3,nullptr,&m)&&!m.bits[0]);});t.join();
    s.bits[0]=1;
    assert(!posix_sigprocmask(1,&s,&old)&&old.bits[0]==8);
    assert(!posix_sigprocmask(2,&s,&old)&&old.bits[0]==9);
    assert(posix_sigprocmask(5,&s,&old)==-1 && err==22 && old.bits[0]==8);
    assert(!posix_sigprocmask(0,nullptr,&old) && !old.bits[3]);
    PortPhdrInfo info{0x800000000,0,200,1};
    PortPhdr ph{1,1,0,1024,0,0,64,0};
    auto read=[&](u64 at,void* out,u64 n){
        if(at==100&&n==sizeof(info))std::memcpy(out,&info,n);
        else if(at==200&&n==sizeof(ph))std::memcpy(out,&ph,n);
        else return false;
        return true;
    };
    assert(MatchPortExecutable(100,info.base+1024,read));
    assert(!MatchPortExecutable(100,info.base+1023,read));
    assert(!MatchPortExecutable(100,info.base+1024+56,read));
    ph.flags=0;assert(!MatchPortExecutable(100,info.base+1024,read));
    ph.flags=1;ph.vaddr=UINT64_MAX;assert(!MatchPortExecutable(100,info.base-1,read));
    assert(!MatchPortExecutable(10,0,read));
}
"""
