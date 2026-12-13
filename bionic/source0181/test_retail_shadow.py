"""Compare FEX backing merges with the two Android Port implementations."""
import re
import tempfile
import subprocess
from pathlib import Path

def check_shadow(src, donor=None, log=None):
    code = Path(__file__).with_name('shadow_test.cpp.in').read_text()
    events = [(4096,0), (4096,4032), (4096,2500), (1024,453), (128,1)]
    reference = ''
    if donor:
        c = (donor/'gpu/shadps4/video_core/buffer_cache/buffer_cache.cpp').read_text()
        a = c.index('constexpr u64 ShadowBlockBytes')
        reference = '#define PORT 1\n' + c[a:c.index('\n}',c.index('void ForEachShadowRun',a))+2]
        events = [(int(n),int(k)) for n,k in re.findall(
            r'Buffer merge: guest data at 0x\w+ \((\d+) bytes\) kept (\d+) bytes',
            log.read_text(errors='replace'))]
        assert events
    with tempfile.TemporaryDirectory() as d:
        unit = Path(d)/'merge.cpp'
        unit.write_text(code.replace('@PORT@',reference))
        subprocess.run(['c++','-std=c++23','-O2','-fsanitize=undefined','-fno-sanitize-recover=all',
                        '-I',str(src),str(unit),'-o',str(unit.with_suffix(''))],check=True)
        subprocess.run([str(unit.with_suffix(''))],input=''.join(f'{n} {k}\n' for n,k in events),
                       text=True,check=True,stdout=subprocess.DEVNULL)
        print('Retail merge passed',len(events),'profiles',sum(n for n,_ in events),'bytes',
              sum(k for _,k in events),'rewritten equal bytes')

if __name__=='__main__':
    import sys
    check_shadow(*map(Path,sys.argv[1:]))
