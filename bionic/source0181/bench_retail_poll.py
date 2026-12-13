"""A/B scheduler benchmark. FIONREAD is a syscall cost control, never a GPU time estimate."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from test_pending_poll import make_program

BENCH = r"""
#include <chrono>
template<bool Pending>
void bench(const char* serial, u32 n) {
    Common::ElfInfo::serial=serial;
    Vulkan::Scheduler s;
    Vulkan::Rasterizer r{s};
    int count=0;
    if(Pending) {
        s.DeferOperation([&]{++count;});
        Vulkan::PublishRecorded(s,1,0);
    }
    std::array<long,9> samples{};
    for(auto& us:samples) {
        auto start=std::chrono::steady_clock::now();
        for(u32 i=0;i<n;i++) Vulkan::HotCall(r,i);
        us=std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now()-start).count();
    }
    std::ranges::sort(samples);
    assert(!count);
    printf("%s n=%u pending=%d queries=%lu median_us=%ld\n",serial,n,Pending,
        (unsigned long)s.instance.device.queries/9,samples[4]);
    if(Pending) {
        s.instance.device.counter=1;
        s.PopPendingOperations();
        assert(count==1);
    }
}
int main(){
    int fds[2];
    if(pipe(fds)) return 2;
    probe_fd=fds[0];
    bench<false>("CUSA02299",524288);
    bench<true>("CUSA02299",524288);
    bench<false>("CUSA18723",1048576);
    bench<true>("CUSA18723",1048576);
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trees", type=Path, nargs="+")
    with tempfile.TemporaryDirectory() as directory:
        p = Path(directory)
        for root in parser.parse_args().trees:
            print(root, flush=True)
            src = make_program(root)[0].split("int main(){")[0] + BENCH
            src = src.replace("++queries;return", "int n=0;assert(ioctl(probe_fd,FIONREAD,&n)==0);++queries;return")
            assert "FIONREAD" in src
            src = '#include <array>\n#include <sys/ioctl.h>\n#include <unistd.h>\nint probe_fd;\n' + src
            (p/"bench.cpp").write_text(src)
            subprocess.run(["c++", "-std=c++23", "-O2", "-pthread", "-I", str(root/"src"),
                            str(p/"bench.cpp"), "-o", str(p/"bench")], check=True)
            subprocess.run([str(p/"bench")], check=True)


if __name__ == "__main__":
    main()
