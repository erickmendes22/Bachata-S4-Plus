"""Compare lines shared by the three retail Ports to the expanded Bachata tree."""
import argparse
import re
import subprocess
from pathlib import Path


def files(root, port):
    base = root / 'gpu/shadps4' if port else root / 'src'
    result = {}
    for folder in ('video_core', 'shader_recompiler'):
        if not (base / folder).is_dir():
            raise ValueError(base / folder)
        for path in (base / folder).rglob('*'):
            if path.suffix in ('.cpp','.c','.h','.hpp','.inl','.inc','.comp','.frag','.vert','.glsl') and path.name != 'renderdoc.cpp':
                result[str(path.relative_to(base))] = path
    if port:
        for path in (root/'src').glob('runtime_*.c'):
            result['src/'+path.name] = path
    return result


def removed(source, target, size):
    if target is None:
        return set(range(1,size+1))
    proc = subprocess.run(['git','diff','--no-index','--no-ext-diff','--no-color',
                           '--diff-algorithm=histogram','-U0',source,target], capture_output=True)
    if proc.returncode not in (0,1):
        raise RuntimeError(proc.stderr)
    deleted = set()
    for first,count in re.findall(rb'^@@ -(\d+)(?:,(\d+))? \+', proc.stdout, re.M):
        deleted.update(range(int(first),int(first)+int(count or 1)))
    return deleted


def ranges(numbers):
    last = first = None
    for i in sorted(numbers):
        if last is None or i != last+1:
            if last is not None:
                yield f'{first}-{last}'
            first = i
        last = i
    if last is not None:
        yield f'{first}-{last}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('drive','spider','elden','bachata'):
        parser.add_argument(arg,type=Path)
    args = parser.parse_args()
    a,b,c = [files(root,True) for root in (args.drive,args.spider,args.elden)]
    dest = files(args.bachata,False)
    print('path','ports','bachata_vs_drive','common_lines','unmatched_lines','drive_ranges',sep='\t')
    for name in sorted(a.keys() & b.keys() & c.keys()):
        source = a[name]
        data = source.read_bytes()
        n = len(data.splitlines())
        exact = data == b[name].read_bytes() == c[name].read_bytes()
        common = set(range(1,n+1))
        if not exact:
            common -= removed(source,b[name],n) | removed(source,c[name],n)
        other = dest.get(name)
        unmatched = common & removed(source,other,n)
        status = 'other_path' if other is None else 'same' if other.read_bytes()==data else 'changed'
        print(name,'same' if exact else 'mixed',status,len(common),len(unmatched),
              ','.join(ranges(unmatched)) or '-',sep='\t')


if __name__ == '__main__':
    main()
