#!/usr/bin/env python3
"""Export the actual post-overlay core and pinned Android donor source trees.

This is an analysis-only artifact, never an APK or alternative runtime. Keep the
native build/cache/signing workflow unchanged. No third-party libraries, guest
executables, APKs, assets, or build products are collected.
"""
import argparse
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

DONORS = [
    ("elden-151", "erickmendes22/uncharted-android", "1d1923c8823c88bfba740829b7e7428f6824b41b"),
    ("elden-current", "erickmendes22/uncharted-android", "725e68eedf918cfda306ad1333eec617d2282eca"),
    ("spider", "erickmendes22/uncharted-android", "84fc9d5d6c58b408afe2d5899827b4976ff9767b"),
    ("driveclub", "erickmendes22/driveclub-recomp-Arm64-Aot-", "5547c1d27264ef4918f083baee17697dd7a705fe"),
    ("tlou", "erickmendes22/tlou-remastered-android", "315670272b319ca1e77ed417d5839f64fcf049a5"),
    ("order", "erickmendes22/gow3_android_daedalus_fork", "756a4f0cc603b02971d45b36354143249a4fe492"),
    ("sotc", "erickmendes22/ShadowOfTheColossus-Android-Aot", "6556a9f15747395c13b48a058394b00866989b6e"),
    ("iss", "erickmendes22/iss_android", "43c833deb37bc504bf099bbf707a5440103a8cae"),
]
SUFFIXES = {".h", ".hpp", ".hh", ".cpp", ".cc", ".c", ".inc", ".inl", ".S", ".s",
            ".py", ".cmake", ".txt", ".md", ".xml", ".json", ".kt", ".java", ".gradle",
            ".comp", ".frag", ".vert", ".sh", ".patch", ".yml", ".yaml", ".toml"}
SKIP = {"third_party", "externals", "node_modules", "assets", "build", ".git", "vendor", "testdata"}
def wanted(path):
    return (path.suffix in SUFFIXES or path.name in {"CMakeLists.txt", "Makefile", "LICENSE", "AGENTS.md"}) and not any(p in SKIP for p in path.parts)

def cmd(*argv, cwd=None):
    return subprocess.check_output(argv, cwd=cwd)

def add_directory(archive, folder, prefix):
    for f in folder.rglob("*"):
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(folder)
        if wanted(rel) and f.stat().st_size <= 2 * 1024 * 1024:
            archive.write(f, prefix + "/" + rel.as_posix())

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        z.writestr("manifest.json", json.dumps({"bachata": cmd("git", "rev-parse", "HEAD").decode().strip(),
                    "donors": DONORS}, indent=2))
        add_directory(z, args.source / "src", "effective/src")
        for f in ("CMakeLists.txt", ".gitmodules"):
            z.write(args.source / f, "effective/" + f)
        add_directory(z, Path("bionic"), "bachata/bionic")
        z.write("AGENTS.md", "bachata/AGENTS.md")
        for name, repo, revision in DONORS:
            with tempfile.TemporaryDirectory() as d:
                cmd("git", "init", "--quiet", d)
                cmd("git", "fetch", "--quiet", "--depth=1", "https://github.com/" + repo + ".git", revision, cwd=d)
                got = cmd("git", "rev-parse", "FETCH_HEAD", cwd=d).decode().strip()
                if got != revision:
                    raise RuntimeError("Incorrect donor revision: " + name)
                # Keep only text sources, not game content or external libraries.
                listing = cmd("git", "ls-tree", "-r", "-l", "-z", got, cwd=d)
                paths = []
                for entry in listing.split(b"\0"):
                    if not entry:
                        continue
                    meta, raw = entry.split(b"\t", 1)
                    mode, kind, oid, size = meta.decode().split()
                    path = Path(raw.decode())
                    if kind == "blob" and mode != "120000" and int(size) <= 2*1024*1024 and wanted(path):
                        paths.append(path.as_posix())
                if not paths:
                    raise RuntimeError("Empty donor source: " + name)
                # Git archive emits only selected tracked files. Batch pathspecs
                # to avoid the host argument limit on large repositories.
                import io
                import tarfile
                for i in range(0, len(paths), 512):
                    payload = cmd("git", "archive", "--format=tar", got, "--", *paths[i:i+512], cwd=d)
                    with tarfile.open(fileobj=io.BytesIO(payload)) as t:
                        for member in t:
                            if member.isfile():
                                z.writestr("donors/" + name + "/" + member.name, t.extractfile(member).read())
                print(f"SOURCE_AUDIT {name} {got} files={len(paths)}", flush=True)
    print("BACHATA_EFFECTIVE_PORT_SOURCES", args.output, args.output.stat().st_size, flush=True)

if __name__ == "__main__":
    main()
