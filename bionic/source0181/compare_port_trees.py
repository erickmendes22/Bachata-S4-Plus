"""Compare expanded Bachata trees and the four Port roots. Emit a per-path TSV."""
from pathlib import Path
import argparse
import subprocess


def inventory(root):
    return {p.relative_to(root).as_posix(): p
            for area in ('video_core', 'shader_recompiler')
            for p in (root / area).rglob('*')
            if p.suffix in {'.cpp', '.h', '.inl', '.hpp', '.inc', '.c'} and
            p.name != 'renderdoc.cpp'}


def diff(a, b):
    if not a and not b:
        return '-'
    if not a:
        return 'new'
    if not b:
        return 'absent'
    if a.read_bytes() == b.read_bytes():
        return '='
    result = subprocess.run(['git', 'diff', '--no-index', '--no-ext-diff', '--numstat', a, b],
                            capture_output=True, text=True)
    if result.returncode != 1:
        raise RuntimeError(result.stderr)
    added, deleted, _ = result.stdout.split('\t', 2)
    return f'+{added}/-{deleted}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('tlou', 'drive', 'spider', 'elden', 'previous', 'current'):
        parser.add_argument(name, type=Path)
    roots = vars(parser.parse_args())
    trees = {}
    for name, root in roots.items():
        port = name not in ('previous', 'current')
        trees[name] = inventory(root / ('gpu/shadps4' if port else 'src'))
        if not trees[name]:
            parser.error(f'empty tree for {root}')
        if port:
            for p in (root / 'src').glob('runtime_*.c'):
                trees[name]['src/' + p.name] = p
    pairs = [('tlou', b) for b in ('drive', 'spider', 'elden')]
    pairs += [(a, 'current') for a in ('tlou', 'drive', 'spider', 'elden', 'previous')]
    print('path', *(a + '->' + b for a, b in pairs), sep='\t')
    for path in sorted(set().union(*trees.values())):
        print(path, *(diff(trees[a].get(path), trees[b].get(path)) for a, b in pairs), sep='\t')


if __name__ == '__main__':
    main()
