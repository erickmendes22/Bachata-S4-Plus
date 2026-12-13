"""Differential fixtures for real post-overlay code. Optional Port source never enters the APK."""
import argparse
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def method(text, name):
    a = text.index(name)
    return text[a:text.index('\n}', a) + 2]


def check_gaps(src, port=None, old=None, exposure_log=None):
    tc = src / "video_core/texture_cache"
    texture = (tc / "texture_cache.cpp").read_text()
    header = (tc / "texture_cache.h").read_text()
    libc = (HERE.parent / "generic/android_libc_compat.cpp").read_text()
    settings = (src / 'core/emulator_settings.cpp').read_text()
    common = (HERE / 'profile_gaps.cpp.in').read_text()
    with tempfile.TemporaryDirectory() as temp:
        def run(name, code):
            unit = Path(temp) / (name + ".cpp")
            binary = unit.with_suffix('')
            unit.write_text(code)
            subprocess.run(["c++", "-std=c++23", "-O2", "-pthread", "-fsanitize=undefined",
                            "-fno-sanitize-recover=all", "-I", str(src), str(unit), "-o", str(binary)], check=True)
            out = subprocess.check_output([str(binary)], text=True)
            trace = [line for line in out.splitlines() if line.startswith('sample ')]
            print(name, len(trace), 'frames, syncs', sum(int(s.split()[-1]) for s in trace))
            return trace

        cp=(src/'video_core/amdgpu/liverpool.cpp').read_text()
        a=cp.index('const bool pipelined_control =')
        b=cp.index('switch(opcode) {',a)
        c=cp.index('case PM4ItOpcode::Nop:',b)
        run('control_packets',(HERE/'control_packets.cpp.in').read_text()
            .replace('@PROFILE@',cp[a:cp.index(';',a)+1])
            .replace('@CONTROL@',cp[b:c]+'}'))

        def make(lib):
            return (common.replace('@ACCESS@', method(lib,'bool GuestAccess(') + '\n' +
                                   method(lib, 'bool GuestString('))
                    .replace('@PRINTF@', lib[lib.index('enum class PrintKind'):lib.index('void AddPrintfAlias')])
                    .replace('@SETTINGS@', method(settings,'u32 EmulatorSettingsImpl::GetReadbacksMode()'))
                    .replace('@FIELDS@', header[header.index('    std::vector<ImageId> elden_exposure_downloads;'):
                                               header.index('    u64 total_used_memory = 0;')])
                    .replace('@METHODS@', method(texture,'void TextureCache::QueueEldenExposure(') + '\n' +
                             method(texture,'void TextureCache::DownloadEldenExposure(')))

        cp = (src / 'video_core/amdgpu/liverpool.cpp').read_text()
        guards = []
        for marker in ('DebugMarkerPush', 'DebugColorMarkerPush', 'DebugMarkerPop'):
            start = cp.index('case PM4CmdNop::PayloadType::' + marker + ': {')
            guards.append(cp[cp.index('{', start)+1:cp.index('if (guest_markers_enabled)', start)])
        run('markers', """#include <initializer_list>
#include <cassert>
int main() {
    for (bool port_registers : {true,false})
        for (bool guest_markers_enabled : {true,false}) {
            int drains=0;
            auto DrainDrawQueue=[&]{++drains;};
            for(int i=0;i<2000;++i) {
""" + ''.join(guards) + """
            }
            assert(drains==(port_registers && !guest_markers_enabled ? 0 : 6000));
        }
}
""")
        candidate = make(libc)
        trace = run('candidate', candidate)
        assert len(trace) == 256
        if exposure_log:
            import re
            events = re.findall(r'Elden exposure readback: addr=(0x\w+), .*published=1, frame age=(\d+), waited=(\d+)', exposure_log.read_text(errors='replace'))
            assert events and len(events)<=len(trace)
            slots = {}
            for i,(addr,age,waited) in enumerate(events):
                assert slots.setdefault(addr,len(slots))==i%4
                _,frame,value,wait = trace[i].split()
                assert (int(frame), i+1-int(value), wait) == (i,int(age),waited)
            print('Matched recorded exposure events',len(events))
        if port:
            donor = port / 'gpu/shadps4/video_core/texture_cache'
            h = (donor / 'texture_cache.h').read_text()
            c = (donor / 'texture_cache.cpp').read_text()
            fields = h[h.index('    std::vector<ImageId> exposure_downloads;'):h.index('    u64 total_used_memory = 0;')]
            functions = method(c,'void TextureCache::QueueExposureReadback(') + '\n' + method(c,'void TextureCache::DownloadExposureSamples(')
            reference = candidate.replace('@DONOR@', fields + '\n    void DownloadExposureSamples();').replace('@REF@',functions)
            assert trace == run('port', '#define DONOR 1\n'+reference)
        if old:
            run('old_format', '#define OLD_FORMAT 1\n'+make(old.read_text()))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--elden-port', type=Path)
    p.add_argument('--old-libc', type=Path)
    p.add_argument('--exposure-log',type=Path)
    args = p.parse_args()
    check_gaps((args.source / 'src').resolve(), args.elden_port, args.old_libc, args.exposure_log)
